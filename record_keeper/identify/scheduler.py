"""When to ask the identifier, and whether the answer still applies.

An :class:`~.identification.Identifier` is how to ask. This is when: a due
time, a retry budget that grows its spacing, a deferral when playback resumes
into a clip that would be mostly the quiet stretch before it, and a
cancellation when the session moves past what a clip was taken from.

The call is submit/apply, never inline. A synchronous POST stopped the loop
measuring audio, and a stall as long as an inter-track gap made that gap
vanish: no silence, no resume, no boundary, no webhook. So the clip goes out
in one step and the answer is weighed in a later one, on the loop.

What crosses into the task is a copy (the clip, the attempt, the moment it was
captured), never anything the loop can change while it runs. Two things guard
the answer on the way back. ``captured_at`` is what the caller must anchor the
result in time by, because the play offset is measured against the clip that
was sent, so anchoring to the reply slides every track start later by the
whole round trip. The epoch records whether the record the clip was taken from
is still the one the session is playing.
"""

from __future__ import annotations

import asyncio
import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Generic, TypeAlias, TypeVar, cast

from .. import journal
from ..config import Config
from ..epoch import Epoch
from ..journal import records
from ..thread import to_thread
from .identification import (
    Identification,
    Identifier,
    IdentifyOutcome,
    Matched,
    Refused,
    Unreachable,
)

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

# A backstop, not the request's deadline: the identifier bounds its own call.
# What this catches is the half behind it — a fuzzy match on a thread, which
# cannot be interrupted — wedging identification for the rest of the side,
# because nothing else would ever clear the flight. Far enough out that the
# identifier's own deadline is what normally fires.
_TASK_BACKSTOP_S = 120.0

# Where local tracking expects an identification to land: an ambiguous
# fingerprint defers to it rather than to the playhead's later position.
Context: TypeAlias = "tuple[int, int] | None"
# What a fingerprint is worth looking up against, whatever that is. The
# caller supplies both the lookup and the type it produces, so the schedule
# can run it inside the task, off the loop, while containing nothing about
# what it is running.
_Resolved = TypeVar("_Resolved")
Resolve: TypeAlias = "Callable[[Identification, Context], Awaitable[_Resolved | None]]"


@dataclass(frozen=True)
class Pending:
    """An identification waiting to run: when it's due and attempts so far.

    Frozen, and replaced rather than edited, because the caller is handed one
    whenever it asks what is scheduled and holds one across a suspension. A
    field written from out there would move a due time or refund a spent
    attempt with nothing to say it had happened.
    """

    due: float
    attempts: int = 0
    deferrals: int = 0  # times a resume pushed `due` back off a quiet stretch


@dataclass
class _InFlight:
    """An identification out on the network, and what it was asked about."""

    task: asyncio.Task[tuple[IdentifyOutcome, object | None]]
    attempt: int
    captured_at: float
    epoch: int


@dataclass(frozen=True)
class Retrying:
    """The budget has more to spend, and the next attempt is due."""

    attempts: int
    due: float


@dataclass(frozen=True)
class GaveUp:
    """The budget is spent. Nothing further is coming for this track."""

    attempts: int


@dataclass(frozen=True)
class Waiting:
    """The service turned the request away; nothing until it lifts."""

    until: float


# What became of a rejected answer. A caller withholding anything on the
# verdict decides for itself what each of these is worth waiting through.
Rejection = Retrying | GaveUp | Waiting


@dataclass(frozen=True)
class Answer(Generic[_Resolved]):
    """What came back, and what it was asked about.

    ``resolved`` is whatever the caller's own lookup made of the fingerprint;
    the schedule carries it without reading it. ``captured_at`` is the only
    correct anchor for anything the answer places in time — the moment it
    arrived is a round trip too late.
    """

    ident: Identification | None
    resolved: _Resolved | None
    attempt: int
    captured_at: float


class IdentifyScheduler(Generic[_Resolved]):
    """An identify call's lifecycle: due, in flight, retried, given up on."""

    def __init__(
        self,
        config: Config,
        identifier: Identifier,
        *,
        clip: Callable[[float], bytes],
        resolve: Resolve[_Resolved],
        epoch: Epoch,
    ):
        self._config = config
        self._identifier = identifier
        self._clip = clip
        self._resolve = resolve
        self._epoch = epoch
        self._pending: Pending | None = None
        self._in_flight: _InFlight | None = None
        # A refusal taken but not yet book-kept. The service turning us away
        # is not an answer about the audio, so it is charged differently.
        self._refusal: Refused | None = None

    # -- what the caller can ask -----------------------------------------------

    @property
    def pending(self) -> Pending | None:
        return self._pending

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
        self._pending = replace(pending, due=deferred, deferrals=pending.deferrals + 1)
        journal.write(
            records.IdentifyDeferred(
                deferrals=self._pending.deferrals,
                delay_s=self._config.audio.sample_s,
            )
        )

    def interrupt(self, reason: str) -> Pending | None:
        """Stop mid-identification, keeping what the budget has left.

        The clip already sent cannot be recalled, so it is dropped and
        charged; what comes back would describe audio from before whatever
        interrupted it. What is handed back is the rest of the budget, to
        resume against fresh audio or to drop — the caller does not learn
        anything about it either way.

        One call rather than the two it used to be, because the order was
        load-bearing and invisible: the drop is what charges the budget, so
        taking the schedule away first quietly refunded the call.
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

    def resume(self, now: float, pending: Pending) -> None:
        """Put a suspended identification back on what's left of its budget."""
        if pending.attempts >= self._config.identify.identify_max_attempts:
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

    def _charge(self, flight: _InFlight) -> None:
        """Spend the budget on a call whose answer is not being used.

        It went out and was paid for, whether it was dropped, arrived about a
        record the session has moved past, or came back unusable. Leaving the
        budget alone would let a side that keeps interrupting identification
        call forever without ever reaching the cap that bounds those calls.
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
            # stray warning at collection, with no record behind it.
            self._journal_error(flight)
        else:
            flight.task.cancel()
        journal.write(records.WorkStale(work="identify", reason=reason))
        # The call was spent whether or not its answer was any use. Leaving
        # the budget untouched would let a side that keeps flapping quiet
        # cancel and re-schedule forever, one call a flap, never reaching the
        # cap that exists to stop that.
        self._charge(flight)

    # -- going out -------------------------------------------------------------

    async def poll(
        self,
        now: float,
        *,
        playing: bool,
        prefer: tuple[int, int] | None,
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
        prefer: tuple[int, int] | None,
        attempt: int = 0,
    ) -> None:
        """Take a clip and send it, leaving the answer to :meth:`take`."""
        # Retries send the whole ring: a longer clip gives the identifier more
        # melodic structure to discriminate with, and by retry time the ring holds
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
            # The value, not the counter: what crosses into the task is a copy
            # of what the session believed when the clip was taken.
            epoch=self._epoch.value,
        )

    async def _ask(
        self, wav: bytes, prefer: tuple[int, int] | None
    ) -> tuple[IdentifyOutcome, _Resolved | None]:
        """The whole round trip: fingerprint the clip, then resolve it.

        Both halves are slow, one on the network and one a fuzzy match over
        the collection, and neither touches anything the loop owns. Only a
        clip that was recognized is worth resolving.
        """
        outcome = await asyncio.wait_for(
            self._identifier.identify(wav), _TASK_BACKSTOP_S
        )
        if isinstance(outcome, Matched):
            return outcome, await self._resolve(outcome.identification, prefer)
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

    def take(self) -> Answer[_Resolved] | None:
        """The answer to an identification that has come back, if any."""
        flight = self._in_flight
        if flight is None or not flight.task.done():
            return None
        self._in_flight = None
        if not self._epoch.still_current(flight.epoch):
            # The needle moved while this was out: the answer is about a
            # record the session has already moved past.
            journal.write(records.WorkStale(work="identify", reason="epoch"))
            self._charge(flight)
            return None
        try:
            outcome, resolved = flight.task.result()
        except TimeoutError:
            journal.write(
                records.WorkTimedOut(work="identify", waited_s=_TASK_BACKSTOP_S)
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
                records.WorkFailed(
                    work="identify",
                    error=repr(error),
                    traceback="".join(traceback.format_exception(error)),
                )
            )
            outcome, resolved = Unreachable(error=repr(error)), None
        if isinstance(outcome, Refused):
            # Nothing is coming from this service for a while. Remembered
            # rather than acted on here, because what it costs the budget and
            # what it means for the caller's held events are both settled when
            # the answer is book-kept.
            self._refusal = outcome
        return Answer(
            ident=outcome.identification if isinstance(outcome, Matched) else None,
            resolved=cast("_Resolved | None", resolved),
            attempt=flight.attempt,
            captured_at=flight.captured_at,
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
            # the budget is untouched: an attempt spent on a call that reached
            # no fingerprint leaves the track unidentified once the refusal
            # lifts.
            self._pending = replace(pending, due=now + refusal.retry_after_s)
            return Waiting(until=self._pending.due)
        attempts = pending.attempts + 1
        if attempts >= self._config.identify.identify_max_attempts:
            journal.write(records.IdentifyGaveUp(attempts=attempts))
            self._pending = None
            return GaveUp(attempts=attempts)
        # Growing spacing drifts later attempts past an intro that won't
        # fingerprint and into the track proper. The cap keeps the tail of a
        # long budget sampling regularly rather than trailing off.
        due = now + min(
            self._config.audio.sample_s * (1 + _RETRY_GROWTH * attempts),
            _RETRY_MAX_S,
        )
        self._pending = replace(pending, attempts=attempts, due=due)
        return Retrying(attempts=attempts, due=due)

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
