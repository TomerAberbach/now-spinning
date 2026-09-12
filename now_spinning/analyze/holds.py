"""The two transitions held back until what happens next settles them.

A gap is held until a resume proves it real: quiet passages misread as gaps,
and if the same track resumes, neither the gap nor the resume reaches the
sinks. A run-out is held until it survives its window: a last track's quiet
fade can blip into run-out and right back. Each is one object here, holding
the stamped observation and what settling it takes, so the album sequences
them rather than keeping their state in its own attributes.

Both emit through the reporter they are handed. What the hold means for the
identify schedule stays with the album, which holds the schedule.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from .. import journal
from ..journal import entries
from .report import Observation, PlaybackReporter
from .scheduler import PendingIdentify

# A run_out_groove must survive this long before it is announced: a last
# track's quiet fade can blip into run-out and right back (real blips revert
# within ~6 s), while a genuine run-out persists until the needle lifts
# (16 s+ across recorded sessions).
RUN_OUT_CONFIRM_S = 12.0


@dataclass
class _HeldGap:
    observed: Observation
    # The resume held with the gap when local tracking can't judge it, for
    # the identification to arbitrate.
    resume: Observation | None = None
    # An identification the hold paused, until the gap proves real (drop it)
    # or spurious (resume it).
    interrupted: PendingIdentify | None = None


class GapHold:
    """The one gap held back, if there is one, and what settles it."""

    def __init__(self, reporter: PlaybackReporter):
        self._reporter = reporter
        self._gap: _HeldGap | None = None

    @property
    def holding(self) -> bool:
        return self._gap is not None

    @property
    def arbitrating(self) -> bool:
        """Whether the resume is held with the gap, for an identification to
        judge: the moment local tracking expects the next track rather than
        the one whose expected end the playhead just crossed."""
        return self._gap is not None and self._gap.resume is not None

    @property
    def began_at(self) -> float | None:
        """When the held gap's quiet began, on the time base."""
        return None if self._gap is None else self._gap.observed.now

    def hold(self, observed: Observation, interrupted: PendingIdentify | None) -> bool:
        """Withhold a gap. Returns whether it is a new hold.

        Quiet again while a held gap is being arbitrated continues the
        original hold: the brief music burst wasn't worth reporting, so the
        resume held with the gap is dropped and the arbitrating
        identification keeps its schedule, or a very quiet next track (each
        flap re-deferring it) could starve it forever.

        ``interrupted`` is the identification the new hold paused, and is
        only read for a new hold.
        """
        if self._gap is not None:
            self._gap.resume = None
            journal.write(entries.GapContinued())
            return False
        self._gap = _HeldGap(observed=observed, interrupted=interrupted)
        journal.write(entries.GapHeld())
        return True

    def take_interrupted(self) -> PendingIdentify | None:
        """Take the paused identification off the hold, if it paused one."""
        if self._gap is None:
            return None
        interrupted, self._gap.interrupted = self._gap.interrupted, None
        return interrupted

    def arbitrate(self, resume: Observation) -> None:
        """Keep holding both events until an identification judges the resume."""
        assert self._gap is not None
        self._gap.resume = resume
        journal.write(entries.GapArbitrating())

    def suppress(self, *, held: bool = False) -> None:
        """Drop the held gap: the same track is still playing.

        Externally nothing happened, so neither the gap nor the resume is
        emitted. ``held`` says an arbitration decided it, for the journal.
        """
        self._gap = None
        journal.write(entries.GapSuppressed(held=held))

    async def flush(self, now: float, *, side_ended: bool | None = None) -> None:
        """Report the held gap, and the resume held with it if there is one.

        ``side_ended`` overrides what the hold stamped, for a caller that has
        since learned the quiet ended the side.
        """
        gap = self._gap
        if gap is None:
            return
        self._gap = None
        journal.write(entries.GapFlushed(with_resume=gap.resume is not None))
        observed = gap.observed
        if side_ended is not None:
            observed = replace(observed, side_ended=side_ended)
        await self._reporter.emit(observed, now)
        if gap.resume is not None:
            await self._reporter.emit(gap.resume, now)


class RunOutHold:
    """The run-out held back, if there is one, until it survives its window."""

    def __init__(self, *, confirm_s: float = RUN_OUT_CONFIRM_S):
        self._confirm_s = confirm_s
        self._run_out: Observation | None = None

    @property
    def holding(self) -> bool:
        return self._run_out is not None

    def hold(self, observed: Observation) -> None:
        self._run_out = observed
        journal.write(entries.RunOutHeld())

    def suppress(self) -> None:
        """Drop it: the needle went back to playing within the window, so
        the quiet was a fade still playing."""
        self._run_out = None
        journal.write(entries.RunOutSuppressed())

    def take_confirmed(self, now: float) -> Observation | None:
        """The held run-out, once it has survived its window."""
        run_out = self._run_out
        if run_out is None or now - run_out.now < self._confirm_s:
            return None
        return self.take()

    def take(self) -> Observation | None:
        """The held run-out, confirmed by whatever the caller learned."""
        run_out, self._run_out = self._run_out, None
        if run_out is not None:
            journal.write(entries.RunOutConfirmed())
        return run_out
