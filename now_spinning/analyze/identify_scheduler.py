from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace

from .. import journal
from ..audio.clips import Clip
from ..collection.collection import Readings
from ..collection.release import TrackRef
from ..config import AudioConfig, IdentifyConfig
from ..generation import SessionGeneration
from ..identify.identification import (
    ClipUnusable,
    Identification,
    Identifier,
    IdentifyOutcome,
    Recognized,
    Refused,
    Unreachable,
    Unrecognized,
)
from ..journal import entries
from ..offload import Answered, Dropped, Failed, Offloaded, Stale
from ..thread import to_thread
from .resolve import Resolution, Resolver

# Each retry waits this much longer than the last, as a fraction of clip_s,
# so later clips drift past an intro that failed to fingerprint. The cap
# keeps a long run of attempts sampling the track regularly.
_RETRY_GROWTH = 0.5
_RETRY_MAX_S = 45.0

# A track flapping in and out of quiet must not defer its identification
# for the whole side. A clip with some quiet in it can still fail.
_MAX_DEFERRALS = 3

# Not the request's deadline: the identifier bounds its own call. This
# catches the fuzzy match behind it, which runs on a thread and cannot be
# interrupted, so nothing else would ever clear the flight.
_TASK_BACKSTOP_S = 120.0


@dataclass(frozen=True)
class PendingIdentify:
    due: float
    attempts: int = 0
    deferrals: int = 0


@dataclass
class _InFlight:
    work: Offloaded[tuple[IdentifyOutcome, Resolution | None]]
    attempt: int
    captured_at: float
    clip_s: float


@dataclass(frozen=True)
class Retrying:
    attempts: int
    due: float


@dataclass(frozen=True)
class GaveUp:
    attempts: int


@dataclass(frozen=True)
class Waiting:
    until: float


Rejection = Retrying | GaveUp | Waiting


@dataclass(frozen=True)
class Identified:
    ident: Identification
    readings: Readings | None
    candidates: tuple[Identification, ...]
    attempt: int
    captured_at: float
    clip_s: float

    def measured_at(self) -> float:
        """When ``ident.play_offset_ms`` was measured, on the time base.

        The identifier matched a region of the clip, so the end of the clip
        differs from the end of what matched.
        """
        if self.ident.sample_end_ms is None:
            return self.captured_at
        return self.captured_at - (self.clip_s - self.ident.sample_end_ms / 1000)


@dataclass(frozen=True)
class Unidentified:
    outcome: Unrecognized | ClipUnusable | Refused | Unreachable
    attempt: int


IdentifyAnswer = Identified | Unidentified


def _answer(
    flight: _InFlight, outcome: IdentifyOutcome, resolved: Resolution | None
) -> IdentifyAnswer:
    if not isinstance(outcome, Recognized):
        return Unidentified(outcome=outcome, attempt=flight.attempt)
    return Identified(
        ident=outcome.best if resolved is None else resolved.identification,
        readings=None if resolved is None else resolved.readings,
        candidates=outcome.identifications,
        attempt=flight.attempt,
        captured_at=flight.captured_at,
        clip_s=flight.clip_s,
    )


class IdentifyScheduler:
    def __init__(
        self,
        audio: AudioConfig,
        identify: IdentifyConfig,
        identifier: Identifier,
        *,
        clip: Callable[[float], Clip],
        resolve: Resolver,
        generation: SessionGeneration,
    ):
        self._audio = audio
        self._identify = identify
        self._identifier = identifier
        self._clip = clip
        self._resolve = resolve
        self._generation = generation
        self._pending: PendingIdentify | None = None
        self._in_flight: _InFlight | None = None

    @property
    def pending(self) -> PendingIdentify | None:
        return self._pending

    def schedule(self, now: float, reason: str, *, delay: float | None = None) -> None:
        if delay is None:
            delay = self._audio.clip_s
        journal.write(entries.IdentifyScheduled(reason=reason, delay_s=delay))
        self._pending = PendingIdentify(due=now + delay)

    def defer(self, now: float) -> None:
        pending = self._pending
        if pending is None or pending.deferrals >= _MAX_DEFERRALS:
            return
        deferred = now + self._audio.clip_s
        if deferred <= pending.due:
            return
        self._pending = replace(pending, due=deferred, deferrals=pending.deferrals + 1)
        journal.write(
            entries.IdentifyDeferred(
                deferrals=self._pending.deferrals,
                delay_s=self._audio.clip_s,
            )
        )

    def interrupt(self, reason: str) -> PendingIdentify | None:
        self._cancel(reason)
        pending, self._pending = self._pending, None
        return pending

    def abandon(self, reason: str) -> None:
        self._cancel(reason)
        self._pending = None

    async def aclose(self) -> None:
        flight = self._in_flight
        self._cancel("shutdown")
        self._pending = None
        if flight is not None:
            await flight.work.wait()

    def resume(self, now: float, pending: PendingIdentify) -> None:
        if pending.attempts >= self._identify.max_attempts:
            journal.write(entries.IdentifyGaveUp(attempts=pending.attempts))
            return
        journal.write(
            entries.IdentifyScheduled(reason="resumed", delay_s=self._audio.clip_s)
        )
        self._pending = PendingIdentify(
            due=now + self._audio.clip_s, attempts=pending.attempts
        )

    def _count_attempt(self, flight: _InFlight) -> None:
        if self._pending is not None:
            self._pending = replace(self._pending, attempts=flight.attempt + 1)

    def _cancel(self, reason: str) -> None:
        flight = self._in_flight
        if flight is None:
            return
        self._in_flight = None
        # Cancelling a task that has already finished does nothing, so an
        # error it holds would only ever appear as a stray warning.
        error = flight.work.error()
        if error is not None:
            journal.write(entries.WorkFailed.of(error, work="identify"))
        flight.work.cancel()
        journal.write(entries.WorkStale(work="identify", reason=reason))
        self._count_attempt(flight)

    async def poll(
        self,
        now: float,
        *,
        playing: bool,
        prefer: TrackRef | None,
    ) -> None:
        pending = self._pending
        if pending is None or self._in_flight is not None or not playing:
            return
        if now < pending.due:
            return
        await self.submit(now, prefer=prefer, attempt=pending.attempts)

    async def submit(
        self,
        now: float,
        *,
        prefer: TrackRef | None,
        attempt: int = 0,
    ) -> None:
        # By retry time the ring holds only music, and a longer clip gives
        # the identifier more to discriminate with. On the first attempt it
        # would reach back into the needle drop.
        seconds = self._audio.clip_s if attempt == 0 else self._audio.ring_s
        clip = await to_thread(self._clip, seconds)
        measured = clip.measurement
        journal.write(
            entries.IdentifyRequest(
                attempt=attempt + 1,
                seconds=seconds,
                clip_start_t=journal.elapsed(now - seconds),
                clip_end_t=journal.elapsed(now),
                bytes=len(clip.wav),
                rate=measured.rate,
                samples=measured.samples,
                channel_imbalance_db=measured.channel_imbalance_db,
                rms_dbfs=measured.rms_dbfs,
                peak_dbfs=measured.peak_dbfs,
                clamped=measured.clamped,
                antialias_loss_db=measured.antialias_loss_db,
                above_cutoff_db=measured.above_cutoff_db,
            )
        )
        self._in_flight = _InFlight(
            work=Offloaded(
                asyncio.create_task(self._ask(clip.wav, prefer), name="identify"),
                work="identify",
                generation=self._generation,
            ),
            attempt=attempt,
            captured_at=now,
            clip_s=seconds,
        )

    async def _ask(
        self, wav: bytes, prefer: TrackRef | None
    ) -> tuple[IdentifyOutcome, Resolution | None]:
        outcome = await asyncio.wait_for(
            self._identifier.identify(wav), _TASK_BACKSTOP_S
        )
        if isinstance(outcome, Recognized):
            return outcome, await self._resolve(outcome.identifications, prefer)
        return outcome, None

    async def wait_for_answer(self) -> None:
        flight = self._in_flight
        if flight is not None:
            await flight.work.wait()

    def take(self) -> IdentifyAnswer | None:
        flight = self._in_flight
        if flight is None or not flight.work.done:
            return None
        self._in_flight = None
        match flight.work.collect():
            case Answered(value=(outcome, resolved)):
                pass
            case Stale():
                self._count_attempt(flight)
                return None
            case Dropped():
                return None
            case Failed(error=error):
                outcome, resolved = _unreachable(error), None
        return _answer(flight, outcome, resolved)

    def stop_asking(self) -> None:
        self._pending = None

    def refused(self, now: float, refusal: Refused) -> Waiting | None:
        pending = self._pending
        if pending is None:
            return None
        self._pending = replace(pending, due=now + refusal.retry_after_s)
        journal.write(
            entries.IdentifyScheduled(reason="refused", delay_s=refusal.retry_after_s)
        )
        return Waiting(until=self._pending.due)

    def rejected(self, now: float) -> Rejection | None:
        pending = self._pending
        if pending is None:
            return None
        attempts = pending.attempts + 1
        if attempts >= self._identify.max_attempts:
            journal.write(entries.IdentifyGaveUp(attempts=attempts))
            self._pending = None
            return GaveUp(attempts=attempts)
        due = now + min(
            self._audio.clip_s * (1 + _RETRY_GROWTH * attempts),
            _RETRY_MAX_S,
        )
        self._pending = replace(pending, attempts=attempts, due=due)
        journal.write(entries.IdentifyScheduled(reason="retry", delay_s=due - now))
        return Retrying(attempts=attempts, due=due)


def _unreachable(error: BaseException) -> Unreachable:
    if isinstance(error, TimeoutError):
        journal.write(entries.WorkTimedOut(work="identify", waited_s=_TASK_BACKSTOP_S))
        return Unreachable(error="timed out")
    journal.write(entries.WorkFailed.of(error, work="identify"))
    return Unreachable(error=repr(error))
