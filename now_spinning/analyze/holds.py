from __future__ import annotations

from dataclasses import dataclass, replace

from .. import journal
from ..journal import entries
from .identify_scheduler import PendingIdentify
from .playback_reporter import PlaybackReporter, StampedTransition

# Measured: a quiet fade that blips into run-out reverts within ~6 s, and a
# real run-out lasts 16 s or more, until the needle lifts.
RUN_OUT_CONFIRM_S = 12.0


@dataclass
class _HeldGap:
    observed: StampedTransition
    resume: StampedTransition | None = None
    interrupted: PendingIdentify | None = None


class GapHold:
    def __init__(self, reporter: PlaybackReporter):
        self._reporter = reporter
        self._gap: _HeldGap | None = None

    @property
    def holding(self) -> bool:
        return self._gap is not None

    @property
    def arbitrating(self) -> bool:
        return self._gap is not None and self._gap.resume is not None

    @property
    def began_at(self) -> float | None:
        return None if self._gap is None else self._gap.observed.now

    def hold(
        self, observed: StampedTransition, interrupted: PendingIdentify | None
    ) -> None:
        """A hold while one is held continues it: the resume held with it is
        dropped and ``interrupted`` is ignored, or each flap of a very quiet
        next track would re-defer the arbitrating identification."""
        if self._gap is not None:
            self._gap.resume = None
            journal.write(entries.GapContinued())
            return
        self._gap = _HeldGap(observed=observed, interrupted=interrupted)
        journal.write(entries.GapHeld())

    def take_interrupted(self) -> PendingIdentify | None:
        if self._gap is None:
            return None
        interrupted, self._gap.interrupted = self._gap.interrupted, None
        return interrupted

    def arbitrate(self, resume: StampedTransition) -> None:
        assert self._gap is not None
        self._gap.resume = resume
        journal.write(entries.GapArbitrating())

    def suppress(self, *, held: bool = False) -> None:
        """``held`` records that an arbitration decided it."""
        self._gap = None
        journal.write(entries.GapSuppressed(held=held))

    async def flush(self, now: float, *, side_ended: bool | None = None) -> None:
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
    def __init__(self, *, confirm_s: float = RUN_OUT_CONFIRM_S):
        self._confirm_s = confirm_s
        self._run_out: StampedTransition | None = None

    @property
    def holding(self) -> bool:
        return self._run_out is not None

    def hold(self, observed: StampedTransition) -> None:
        self._run_out = observed
        journal.write(entries.RunOutHeld())

    def suppress(self) -> None:
        self._run_out = None
        journal.write(entries.RunOutSuppressed())

    def take_confirmed(self, now: float) -> StampedTransition | None:
        run_out = self._run_out
        if run_out is None or now - run_out.now < self._confirm_s:
            return None
        return self.take()

    def take(self) -> StampedTransition | None:
        """Confirmed by what happened next rather than by its window."""
        run_out, self._run_out = self._run_out, None
        if run_out is not None:
            journal.write(entries.RunOutConfirmed())
        return run_out
