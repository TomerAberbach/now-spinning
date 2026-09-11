"""When to ask the identifier, and whether the answer still applies.

An :class:`~.identification.Identifier` is how to ask. This is when: a due
time, retries that grow their spacing, a deferral when playback resumes
into a clip that would be mostly the quiet stretch before it, and a
cancellation when the session moves past what a clip was taken from.

The call is submit/apply, never inline. A synchronous POST stopped the loop
measuring audio, and a stall as long as an inter-track gap made that gap
vanish: no silence, no resume, no boundary, no webhook. So the clip goes out
in one step and the answer is weighed in a later one, on the loop.

What crosses into the task is a copy (the clip, the attempt, the moment it was
captured), never anything the loop can change while it runs. Two things guard
the answer on the way back. ``IdentifyAnswer.measured_at`` is what the caller
must anchor the result in time by, because the play offset is measured against
the clip that was sent, so anchoring to the reply slides every track start
later by the whole round trip. The session's generation says whether the
record the clip was taken from is still the one the session is playing.
"""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Generic, TypeAlias, TypeVar, cast

from .. import journal
from ..audio.clips import Clip
from ..config import Config
from ..generation import SessionGeneration
from ..journal import entries
from ..thread import to_thread
from .identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    Refused,
    Unreachable,
)

# Each retry waits this much longer than the last (fractions of clip_s):
# back-to-back retries would all clip the same generic intro that just
# failed to fingerprint, but drifting too deep costs context latency.
_RETRY_GROWTH = 0.5
# Ceiling on that growth, so enough attempts to span a whole track still take
# clips from it regularly rather than leaving minutes unexamined at the end.
_RETRY_MAX_S = 45.0

# How many times a resumed playback may push a due identification back before
# it fires anyway. Sampling the moment music returns would clip the quiet
# stretch that just interrupted it, but a track flapping in and out of quiet
# must not defer its identification forever: a clip with some of that quiet
# still in it probably fails, but that beats never asking.
_MAX_DEFERRALS = 3

# A backstop, not the request's deadline: the identifier bounds its own call.
# What this catches is the half behind it — a fuzzy match on a thread, which
# cannot be interrupted — wedging identification for the rest of the side,
# because nothing else would ever clear the flight. Far enough out that the
# identifier's own deadline is what normally fires.
_TASK_BACKSTOP_S = 120.0

# Where local tracking expects an identification to land, and what a
# fingerprint is worth looking up against — whatever those turn out to be. The
# caller supplies the lookup and both types it speaks in, so the schedule can
# run it inside the task, off the loop, while containing nothing about what it
# is running or where it thinks the needle is.
_Context = TypeVar("_Context")
_Resolved = TypeVar("_Resolved")


@dataclass(frozen=True)
class Resolution(Generic[_Resolved]):
    """What a lookup made of a clip's candidates, and which one it took.

    The identifier ranks candidates on the audio, and the lookup may take
    one it ranked lower. Everything the answer is anchored by — the play
    offset, the duration, the confidence — is the taken candidate's, so it
    travels beside what the lookup produced rather than being re-derived
    from the ranking.
    """

    identification: Identification
    resolved: _Resolved


Resolve: TypeAlias = "Callable[[Sequence[Identification], _Context | None], Awaitable[Resolution[_Resolved] | None]]"  # noqa: E501


@dataclass(frozen=True)
class PendingIdentify:
    """An identification waiting to run: when it's due and attempts so far.

    Frozen, and replaced rather than edited, because the caller is handed one
    whenever it asks what is scheduled and holds one across a suspension. A
    field written from out there would move a due time or erase a counted
    attempt with nothing to say it had happened.
    """

    due: float
    attempts: int = 0
    deferrals: int = 0  # times a resume pushed `due` back off a quiet stretch


@dataclass
class _InFlight:
    """An identification out on the network, and what it was asked about."""

    task: asyncio.Task[tuple[IdentifyOutcome, Resolution[Any] | None]]
    attempt: int
    captured_at: float
    clip_s: float
    generation: int


@dataclass(frozen=True)
class Retrying:
    """Attempts remain, and the next one is due."""

    attempts: int
    due: float


@dataclass(frozen=True)
class GaveUp:
    """Every attempt is used. Nothing further is coming for this track."""

    attempts: int


@dataclass(frozen=True)
class Waiting:
    """The service turned the request away; nothing until it lifts."""

    until: float


# What became of a rejected answer. A caller withholding anything on the
# verdict decides for itself what each of these is worth waiting through.
Rejection = Retrying | GaveUp | Waiting


@dataclass(frozen=True)
class IdentifyAnswer(Generic[_Resolved]):
    """What came back, and what it was asked about.

    ``ident`` is the recording the answer is about: the one the lookup took,
    or the identifier's own first where it took none. ``resolved`` is
    whatever the lookup made of it; the schedule carries it without reading
    it. ``candidates`` is every recording the clip was recognized as, for a
    caller that keeps the answer for a second look against a collection that
    has since grown. ``captured_at`` is when the clip was taken, and the
    moment it arrived is a round trip too late to anchor anything to.
    """

    ident: Identification | None
    resolved: _Resolved | None
    candidates: tuple[Identification, ...]
    attempt: int
    captured_at: float
    clip_s: float

    def measured_at(self, ident: Identification) -> float:
        """When ``ident.play_offset_ms`` was measured, on the session's clock.

        The anchor for anything a candidate places in time. Each candidate
        carries its own matched region, so each has its own anchor, and the
        clip's end is a different moment from the end of what matched.
        """
        if ident.sample_end_ms is None:
            return self.captured_at
        return self.captured_at - (self.clip_s - ident.sample_end_ms / 1000)


def _candidate(
    outcome: IdentifyOutcome, resolution: Resolution[Any] | None
) -> Identification | None:
    """Which recording an answer is about, if it is about one at all."""
    if resolution is not None:
        return resolution.identification
    return outcome.best if isinstance(outcome, Matched) else None


class IdentifyScheduler(Generic[_Context, _Resolved]):
    """An identify call's lifecycle: due, in flight, retried, given up on."""

    def __init__(
        self,
        config: Config,
        identifier: Identifier,
        *,
        clip: Callable[[float], Clip],
        resolve: Resolve[_Context, _Resolved],
        generation: SessionGeneration,
    ):
        self._config = config
        self._identifier = identifier
        self._clip = clip
        self._resolve = resolve
        self._generation = generation
        self._pending: PendingIdentify | None = None
        self._in_flight: _InFlight | None = None
        # A refusal taken but not yet book-kept. The service turning us away
        # is not an answer about the audio, so it is charged differently.
        self._refusal: Refused | None = None

    # -- what the caller can ask -----------------------------------------------

    @property
    def pending(self) -> PendingIdentify | None:
        return self._pending

    # -- scheduling ------------------------------------------------------------

    def schedule(self, now: float, reason: str, *, delay: float | None = None) -> None:
        if delay is None:
            delay = self._config.audio.clip_s
        journal.write(entries.IdentifyScheduled(reason=reason, delay_s=delay))
        self._pending = PendingIdentify(due=now + delay)

    def defer(self, now: float) -> None:
        """Hold a due identification back until the ring refills with music.

        A pending identification keeps its due time across the quiet stretch
        that interrupted it, so by the time playback resumes the clip it would
        send is mostly that silence and the audio before it. Wait a full
        clip length instead, but only so many times, or a flapping track could
        defer its identification for the whole side.
        """
        pending = self._pending
        if pending is None or pending.deferrals >= _MAX_DEFERRALS:
            return
        deferred = now + self._config.audio.clip_s
        if deferred <= pending.due:
            return
        self._pending = replace(pending, due=deferred, deferrals=pending.deferrals + 1)
        journal.write(
            entries.IdentifyDeferred(
                deferrals=self._pending.deferrals,
                delay_s=self._config.audio.clip_s,
            )
        )

    def interrupt(self, reason: str) -> PendingIdentify | None:
        """Stop mid-identification, keeping the attempts that remain.

        The clip already sent cannot be recalled, so it is dropped and its
        attempt counted; what comes back would describe audio from before
        whatever interrupted it. What is handed back is the remaining
        attempts, to resume against fresh audio or to drop — the caller does
        not learn anything about it either way.

        One call rather than the two it used to be, because the order was
        load-bearing and invisible: the drop is what counts the attempt, so
        taking the schedule away first quietly erased the call.
        """
        self._cancel(reason)
        pending, self._pending = self._pending, None
        return pending

    def abandon(self, reason: str) -> None:
        """Drop everything: the call that is out and the schedule behind it.

        For when there is nothing left to identify — the needle lifted, the
        side ran out — as opposed to :meth:`interrupt`, which expects to come
        back to it.
        """
        self._cancel(reason)
        self._pending = None

    async def aclose(self) -> None:
        """Drop what is outstanding and wait for it to actually stop.

        Shutdown, and the one place that waits: :meth:`_cancel` asks the task
        to stop and does not watch it go, which is right on a loop that keeps
        running and wrong on one about to end.
        """
        flight = self._in_flight
        self._cancel("shutdown")
        self._pending = None
        if flight is not None:
            await asyncio.gather(flight.task, return_exceptions=True)

    def resume(self, now: float, pending: PendingIdentify) -> None:
        """Put a suspended identification back on the attempts it has left."""
        if pending.attempts >= self._config.identify.max_attempts:
            journal.write(entries.IdentifyGaveUp(attempts=pending.attempts))
            return
        journal.write(
            entries.IdentifyScheduled(
                reason="resumed", delay_s=self._config.audio.clip_s
            )
        )
        self._pending = PendingIdentify(
            due=now + self._config.audio.clip_s, attempts=pending.attempts
        )

    def _count_attempt(self, flight: _InFlight) -> None:
        """Count the attempt for a call whose answer is not being used.

        It went out, whether it was dropped, arrived about a record the
        session has moved past, or came back unusable. Leaving it uncounted
        would let a side that keeps interrupting identification call forever
        without ever reaching the cap that bounds those calls.
        """
        if self._pending is not None:
            self._pending = replace(self._pending, attempts=flight.attempt + 1)

    def _cancel(self, reason: str) -> None:
        """Drop an identification the session has moved past.

        A clip already sent cannot be recalled or paused, and what comes back
        describes audio from before whatever just happened. Cancelling costs
        the one identify call, and keeping it risks seeding from the wrong side
        of a track boundary.
        """
        flight = self._in_flight
        if flight is None:
            return
        self._in_flight = None
        if flight.task.done():
            # Cancelling a task that already came back does nothing, so an
            # error it holds would go unretrieved and appear only as a
            # stray warning at collection, with no entry behind it.
            self._journal_error(flight)
        else:
            flight.task.cancel()
        journal.write(entries.WorkStale(work="identify", reason=reason))
        # The call went out whether or not its answer was any use. Leaving
        # its attempt uncounted would let a side that keeps flapping quiet
        # cancel and re-schedule forever, one call a flap, never reaching the
        # cap that exists to stop that.
        self._count_attempt(flight)

    # -- going out -------------------------------------------------------------

    async def poll(
        self,
        now: float,
        *,
        playing: bool,
        prefer: _Context | None,
    ) -> None:
        """Send a due identification, if one isn't already out."""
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
        prefer: _Context | None,
        attempt: int = 0,
    ) -> None:
        """Take a clip and send it, leaving the answer to :meth:`take`."""
        # Retries send the whole ring: a longer clip gives the identifier more
        # melodic structure to discriminate with, and by retry time the ring holds
        # only music. The first attempt stays at clip_s, because a longer
        # clip that early would reach back into the needle drop.
        seconds = (
            self._config.audio.clip_s if attempt == 0 else self._config.audio.ring_s
        )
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
            task=asyncio.create_task(self._ask(clip.wav, prefer), name="identify"),
            attempt=attempt,
            captured_at=now,
            clip_s=seconds,
            # The value, not the counter: what crosses into the task is a copy
            # of what the session believed when the clip was taken.
            generation=self._generation.value,
        )

    async def _ask(
        self, wav: bytes, prefer: _Context | None
    ) -> tuple[IdentifyOutcome, Resolution[_Resolved] | None]:
        """The whole round trip: fingerprint the clip, then resolve it.

        Both halves are slow, one on the network and one a fuzzy match over
        the collection, and neither touches anything the loop owns. Only a
        clip that was recognized is worth resolving, and every candidate it
        was recognized as goes to the lookup: which of them is the record on
        the platter is a question about the shelf, not about the audio.
        """
        outcome = await asyncio.wait_for(
            self._identifier.identify(wav), _TASK_BACKSTOP_S
        )
        if isinstance(outcome, Matched):
            return outcome, await self._resolve(outcome.identifications, prefer)
        return outcome, None

    # -- coming back -----------------------------------------------------------

    async def wait_for_answer(self) -> None:
        """Wait for the call that is out, if there is one.

        For a caller driving the schedule by hand rather than on the loop's
        own cadence: ``take`` only ever reports an answer that has already
        landed, so without this there is nothing to wait on.
        """
        flight = self._in_flight
        if flight is not None:
            await asyncio.gather(flight.task, return_exceptions=True)

    def take(self) -> IdentifyAnswer[_Resolved] | None:
        """The answer to an identification that has come back, if any."""
        flight = self._in_flight
        if flight is None or not flight.task.done():
            return None
        self._in_flight = None
        if not self._generation.still_current(flight.generation):
            # The needle moved while this was out: the answer is about a
            # record the session has already moved past.
            journal.write(entries.WorkStale(work="identify", reason="generation"))
            self._count_attempt(flight)
            return None
        try:
            outcome, resolved = flight.task.result()
        except TimeoutError:
            journal.write(
                entries.WorkTimedOut(work="identify", waited_s=_TASK_BACKSTOP_S)
            )
            outcome, resolved = Unreachable(error="timed out"), None
        except asyncio.CancelledError:
            return None
        except Exception as error:
            # Anything the round trip raised that isn't a timeout. Left to
            # propagate it would come out of `take` and into the analysis
            # loop, taking the session down over one failed call; the loop has
            # no more idea what to do with it here than it would there.
            journal.write(
                entries.WorkFailed(
                    work="identify",
                    error=repr(error),
                    traceback="".join(traceback.format_exception(error)),
                )
            )
            outcome, resolved = Unreachable(error=repr(error)), None
        if isinstance(outcome, Refused):
            # Nothing is coming from this service for a while. Remembered
            # rather than acted on here, because whether it counts an attempt
            # and what it means for the caller's held events are both settled
            # when the answer is book-kept.
            self._refusal = outcome
        resolution = cast("Resolution[_Resolved] | None", resolved)
        return IdentifyAnswer(
            # The candidate the lookup took, or the identifier's own first
            # where it took none: an answer nothing resolved is still an
            # answer about a recording, and the caller holds it for a
            # collection that may yet grow into it.
            ident=_candidate(outcome, resolution),
            resolved=resolution.resolved if resolution is not None else None,
            candidates=(
                outcome.identifications if isinstance(outcome, Matched) else ()
            ),
            attempt=flight.attempt,
            captured_at=flight.captured_at,
            clip_s=flight.clip_s,
        )

    def stop_asking(self) -> None:
        """Nothing more is wanted from the identifier about this track.

        The answer settled it, or something else did — a collection that grew
        into the record, playback ending. Either way there is no longer
        anything for the schedule to be counting down to.
        """
        self._pending = None
        self._refusal = None

    def rejected(self, now: float) -> Rejection | None:
        """Book-keep a rejected answer, and say what is left to expect.

        ``None`` when nothing was waiting on this any more. What the caller
        does with the rest — how long it is prepared to withhold something on
        an arbitration that may never arrive — is the caller's to decide.
        """
        pending = self._pending
        if pending is None:
            self._refusal = None
            return None
        refusal, self._refusal = self._refusal, None
        if refusal is not None:
            # The service turned the request away rather than answering it, so
            # no attempt is counted: one counted against a call that reached
            # no fingerprint leaves the track unidentified once the refusal
            # lifts.
            self._pending = replace(pending, due=now + refusal.retry_after_s)
            journal.write(
                entries.IdentifyScheduled(
                    reason="refused", delay_s=refusal.retry_after_s
                )
            )
            return Waiting(until=self._pending.due)
        attempts = pending.attempts + 1
        if attempts >= self._config.identify.max_attempts:
            journal.write(entries.IdentifyGaveUp(attempts=attempts))
            self._pending = None
            return GaveUp(attempts=attempts)
        # Growing spacing drifts later attempts past an intro that won't
        # fingerprint and into the track proper. The cap keeps the tail of
        # many attempts taking clips regularly rather than trailing off.
        due = now + min(
            self._config.audio.clip_s * (1 + _RETRY_GROWTH * attempts),
            _RETRY_MAX_S,
        )
        self._pending = replace(pending, attempts=attempts, due=due)
        journal.write(entries.IdentifyScheduled(reason="retry", delay_s=due - now))
        return Retrying(attempts=attempts, due=due)

    @staticmethod
    def _journal_error(flight: _InFlight) -> None:
        if flight.task.cancelled():
            return
        error = flight.task.exception()
        if error is None:
            return
        journal.write(
            entries.WorkFailed(
                work="identify",
                error=repr(error),
                traceback="".join(traceback.format_exception(error)),
            )
        )
