"""When to ask ACRCloud, and whether the answer still applies.

:mod:`.acrcloud` is how to ask. This is when: a due time, a retry budget that
grows its spacing, a deferral when playback resumes into a clip that would be
mostly the quiet stretch before it, and a cancellation when the session moves
past what a clip was taken from.

The call is submit/apply, never inline. A synchronous POST stopped the loop
measuring audio, and a stall as long as an inter-track gap made that gap
vanish: no silence, no resume, no boundary, no webhook. So the clip goes out
in one step and the answer is weighed in a later one, on the loop.

What crosses into the task is a copy (the clip, the attempt, the moment it was
captured), never anything the loop can change while it runs. Two things guard
the answer on the way back. ``captured_at`` is what the caller must anchor the
result in time by, because ACR measures its play offset against the clip it
was sent, so anchoring to the reply slides every track start later by the
whole round trip. The epoch records whether the record the clip was taken from
is still the one the session is playing.
"""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, TypeAlias

from .. import journal
from ..catalog.collection import Match
from ..config import Config
from ..journal import records
from ..models import Identification
from ..offload import to_thread

# Each retry waits this much longer than the last (fractions of sample_s):
# back-to-back retries would all sample the same generic intro that just
# failed to fingerprint, but drifting too deep costs context latency.
_RETRY_GROWTH = 0.5
# Ceiling on that growth, so a budget large enough to span a whole track still
# samples it regularly rather than leaving minutes unexamined at the end.
_RETRY_MAX_S = 45.0

# How many times a resumed playback may push a due identification back before
# it fires anyway. Sampling the moment music returns would clip the quiet
# stretch that just interrupted it, but a track flapping in and out of quiet
# must not defer its identification forever: a clip with some of that quiet
# still in it probably fails, but that beats never asking.
_MAX_DEFERRALS = 3

# Attempts a caller's held events wait for their arbitration before going out
# anyway. Identification keeps trying past this, but the events can't be
# withheld for the whole budget: a webhook minutes late is worse than one a
# later match corrects.
_ARBITRATION_MAX_ATTEMPTS = 3

# Deadline for a whole identify: the POST plus the match behind it. httpx2
# bounds connecting, writing, reading and pooling separately, so a request
# that keeps just barely making progress can outlive `timeout_s` several times
# over without any one phase ever expiring. Four of them is what all four
# phases together are allowed to come to.
_DEADLINE_PHASES = 4

# Where local tracking expects an identification to land: an ambiguous
# fingerprint defers to it rather than to the playhead's later position.
Context: TypeAlias = "tuple[int, int] | None"
# Matching a fingerprint against the collection. Supplied by the caller, so
# the schedule contains nothing about what a collection is while the match
# still happens inside the task, off the loop.
Resolve: TypeAlias = "Callable[[Identification, Context], Awaitable[Match | None]]"


class Identifier(Protocol):
    """The fingerprint service, as the scheduler uses it."""

    @property
    def cool_off_remaining_s(self) -> float: ...

    async def identify(self, wav_bytes: bytes, /) -> Identification | None: ...


@dataclass
class Pending:
    """An identification waiting to run: when it's due and attempts so far."""

    due: float
    attempts: int = 0
    deferrals: int = 0  # times a resume pushed `due` back off a quiet stretch


@dataclass
class _InFlight:
    """An identification out on the network, and what it was asked about."""

    task: asyncio.Task[tuple[Identification | None, Match | None]]
    attempt: int
    captured_at: float
    epoch: int


@dataclass(frozen=True)
class Answer:
    """What came back, and what it was asked about.

    ``captured_at`` is the only correct anchor for anything the answer places
    in time. The moment it arrived is a round trip too late.
    """

    ident: Identification | None
    match: Match | None
    attempt: int
    captured_at: float


class IdentifyScheduler:
    """The ACR call's lifecycle: due, in flight, retried, given up on."""

    def __init__(
        self,
        config: Config,
        acr: Identifier,
        *,
        clip: Callable[[float], bytes],
        resolve: Resolve,
    ):
        self._config = config
        self._acr = acr
        self._clip = clip
        self._resolve = resolve
        self._pending: Pending | None = None
        self._in_flight: _InFlight | None = None

    # -- what the caller can ask -----------------------------------------------

    @property
    def pending(self) -> Pending | None:
        return self._pending

    @property
    def in_flight(self) -> bool:
        return self._in_flight is not None

    # -- scheduling ------------------------------------------------------------

    def schedule(self, now: float, reason: str, *, delay: float | None = None) -> None:
        if delay is None:
            delay = self._config.audio.sample_s
        journal.write(records.IdentifyScheduled(reason=reason, delay_s=delay))
        self._pending = Pending(due=now + delay)

    def defer(self, now: float) -> None:
        """Hold a due identification back until the ring refills with music.

        A pending identification keeps its due time across the quiet stretch
        that interrupted it, so by the time playback resumes the clip it would
        send is mostly that silence and the audio before it. Wait a full
        sample instead, but only so many times, or a flapping track could
        defer its identification for the whole side.
        """
        pending = self._pending
        if pending is None or pending.deferrals >= _MAX_DEFERRALS:
            return
        deferred = now + self._config.audio.sample_s
        if deferred <= pending.due:
            return
        pending.due = deferred
        pending.deferrals += 1
        journal.write(
            records.IdentifyDeferred(
                deferrals=pending.deferrals, delay_s=self._config.audio.sample_s
            )
        )

    def suspend(self) -> Pending | None:
        """Take the pending identification away, to be resumed or dropped."""
        pending, self._pending = self._pending, None
        return pending

    def resume(self, now: float, pending: Pending) -> None:
        """Put a suspended identification back on what's left of its budget."""
        if pending.attempts >= self._config.acr.identify_max_attempts:
            journal.write(records.IdentifyGaveUp(attempts=pending.attempts))
            return
        journal.write(
            records.IdentifyScheduled(
                reason="resumed", delay_s=self._config.audio.sample_s
            )
        )
        self._pending = Pending(
            due=now + self._config.audio.sample_s, attempts=pending.attempts
        )

    def cancel(self, reason: str) -> None:
        """Drop an identification the session has moved past.

        A clip already sent cannot be recalled or paused, and what comes back
        describes audio from before whatever just happened. Cancelling costs
        the one ACR call, and keeping it risks seeding from the wrong side of
        a track boundary.
        """
        flight = self._in_flight
        if flight is None:
            return
        self._in_flight = None
        if flight.task.done():
            # Cancelling a task that already came back does nothing, so an
            # error it holds would go unretrieved and appear only as a
            # stray warning at collection, with no record behind it.
            self._journal_error(flight)
        else:
            flight.task.cancel()
        journal.write(records.WorkStale(work="identify", reason=reason))
        # The call was spent whether or not its answer was any use. Leaving
        # the budget untouched would let a side that keeps flapping quiet
        # cancel and re-schedule forever, one ACR call a flap, never reaching
        # the cap that exists to stop that.
        if self._pending is not None:
            self._pending.attempts = flight.attempt + 1

    def forget(self) -> None:
        """Abandon any pending identification without touching one in flight."""
        self._pending = None

    # -- going out -------------------------------------------------------------

    async def poll(
        self,
        now: float,
        *,
        playing: bool,
        prefer: tuple[int, int] | None,
        epoch: int,
    ) -> None:
        """Send a due identification, if one isn't already out."""
        pending = self._pending
        if pending is None or self._in_flight is not None or not playing:
            return
        if now < pending.due:
            return
        cool_off_s = self._acr.cool_off_remaining_s
        if cool_off_s > 0:
            # ACR is refusing the client and no call will be made, so this
            # must not spend an attempt: a budget spent on calls that never
            # happened leaves the track unidentified even once the cool-off
            # lifts. Wait it out with the budget intact instead.
            pending.due = now + cool_off_s
            journal.write(records.IdentifyCoolingOff(remaining_s=round(cool_off_s, 1)))
            return
        await self.submit(now, prefer=prefer, attempt=pending.attempts, epoch=epoch)

    async def submit(
        self,
        now: float,
        *,
        prefer: tuple[int, int] | None,
        attempt: int = 0,
        epoch: int = 0,
    ) -> None:
        """Take a clip and send it, leaving the answer to :meth:`take`."""
        # Retries send the whole ring: a longer clip gives ACR more melodic
        # structure to discriminate with, and by retry time the ring holds
        # only music. The first attempt stays at sample_s, because a longer
        # clip that early would reach back into the needle drop.
        seconds = (
            self._config.audio.sample_s if attempt == 0 else self._config.audio.ring_s
        )
        wav = await to_thread(self._clip, seconds)
        clip_end = journal.elapsed(now)
        journal.write(
            records.IdentifyRequest(
                attempt=attempt + 1,
                seconds=seconds,
                clip_start_t=round(clip_end - seconds, 3),
                clip_end_t=clip_end,
                bytes=len(wav),
            )
        )
        self._in_flight = _InFlight(
            task=asyncio.create_task(self._ask(wav, prefer), name="identify"),
            attempt=attempt,
            captured_at=now,
            epoch=epoch,
        )

    async def _ask(
        self, wav: bytes, prefer: tuple[int, int] | None
    ) -> tuple[Identification | None, Match | None]:
        """The whole round trip: fingerprint the clip, then resolve it.

        Both halves are slow, one on the network and one a fuzzy match over
        the collection, and neither touches anything the loop owns.
        """
        deadline = self._config.acr.timeout_s * _DEADLINE_PHASES
        ident = await asyncio.wait_for(self._acr.identify(wav), deadline)
        if ident is None:
            return None, None
        return ident, await self._resolve(ident, prefer)

    # -- coming back -----------------------------------------------------------

    def take(self, epoch: int) -> Answer | None:
        """The answer to an identification that has come back, if any."""
        flight = self._in_flight
        if flight is None or not flight.task.done():
            return None
        self._in_flight = None
        if flight.epoch != epoch:
            # The needle moved while this was out: the answer is about a
            # record the session has already moved past.
            journal.write(records.WorkStale(work="identify", reason="epoch"))
            return None
        try:
            ident, match = flight.task.result()
        except TimeoutError:
            deadline = self._config.acr.timeout_s * _DEADLINE_PHASES
            journal.write(records.WorkTimedOut(work="identify", waited_s=deadline))
            ident, match = None, None
        except asyncio.CancelledError:
            return None
        return Answer(
            ident=ident,
            match=match,
            attempt=flight.attempt,
            captured_at=flight.captured_at,
        )

    def accepted(self) -> None:
        """The caller took the answer, so nothing is waiting on ACR."""
        self._pending = None

    def rejected(self, now: float) -> bool:
        """Book-keep a rejected answer.

        Returns whether the caller's held events should go out now: either
        the budget is spent and no verdict is coming, or arbitration has run
        past what events can be withheld for.
        """
        pending = self._pending
        if pending is None:
            return False  # nothing is waiting on this any more
        pending.attempts += 1
        if pending.attempts >= self._config.acr.identify_max_attempts:
            journal.write(records.IdentifyGaveUp(attempts=pending.attempts))
            self._pending = None
            return True
        # Growing spacing drifts later attempts past an intro that won't
        # fingerprint and into the track proper. The cap keeps the tail of a
        # long budget sampling regularly rather than trailing off.
        pending.due = now + min(
            self._config.audio.sample_s * (1 + _RETRY_GROWTH * pending.attempts),
            _RETRY_MAX_S,
        )
        return pending.attempts >= _ARBITRATION_MAX_ATTEMPTS

    @staticmethod
    def _journal_error(flight: _InFlight) -> None:
        if flight.task.cancelled():
            return
        error = flight.task.exception()
        if error is None:
            return
        journal.write(
            records.WorkFailed(
                work="identify",
                error=repr(error),
                traceback="".join(traceback.format_exception(error)),
            )
        )
