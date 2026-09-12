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
    stamped: StampedTransition
    resume_transition: StampedTransition | None = None
    interrupted_identify: PendingIdentify | None = None


class GapHold:
    def __init__(self, playback_reporter: PlaybackReporter):
        self._playback_reporter = playback_reporter
        self._held_gap: _HeldGap | None = None

    @property
    def holding(self) -> bool:
        return self._held_gap is not None

    @property
    def arbitrating(self) -> bool:
        return (
            self._held_gap is not None and self._held_gap.resume_transition is not None
        )

    @property
    def began_at(self) -> float | None:
        return None if self._held_gap is None else self._held_gap.stamped.now

    def hold(
        self, stamped: StampedTransition, interrupted_identify: PendingIdentify | None
    ) -> None:
        """A hold while one is held continues it: the resume held with it is
        dropped and ``interrupted_identify`` is ignored, or each flap of a very quiet
        next track would re-defer the arbitrating identification."""
        if self._held_gap is not None:
            self._held_gap.resume_transition = None
            journal.write(entries.GapContinued())
            return
        self._held_gap = _HeldGap(
            stamped=stamped, interrupted_identify=interrupted_identify
        )
        journal.write(entries.GapHeld())

    def take_interrupted(self) -> PendingIdentify | None:
        if self._held_gap is None:
            return None
        interrupted_identify, self._held_gap.interrupted_identify = (
            self._held_gap.interrupted_identify,
            None,
        )
        return interrupted_identify

    def arbitrate(self, resume_transition: StampedTransition) -> None:
        assert self._held_gap is not None
        self._held_gap.resume_transition = resume_transition
        journal.write(entries.GapArbitrating())

    def drop(self, *, held: bool = False) -> None:
        """``held`` records that an arbitration decided it."""
        self._held_gap = None
        journal.write(entries.GapSuppressed(held=held))

    async def flush(self, now: float, *, side_ended: bool | None = None) -> None:
        held_gap = self._held_gap
        if held_gap is None:
            return
        self._held_gap = None
        journal.write(
            entries.GapFlushed(with_resume=held_gap.resume_transition is not None)
        )
        stamped = held_gap.stamped
        if side_ended is not None:
            stamped = replace(stamped, side_ended=side_ended)
        await self._playback_reporter.emit(stamped, now)
        if held_gap.resume_transition is not None:
            await self._playback_reporter.emit(held_gap.resume_transition, now)


class RunOutHold:
    def __init__(self, *, confirm_s: float = RUN_OUT_CONFIRM_S):
        self._confirm_s = confirm_s
        self._run_out_transition: StampedTransition | None = None

    @property
    def holding(self) -> bool:
        return self._run_out_transition is not None

    def hold(self, stamped: StampedTransition) -> None:
        self._run_out_transition = stamped
        journal.write(entries.RunOutHeld())

    def drop(self) -> None:
        self._run_out_transition = None
        journal.write(entries.RunOutSuppressed())

    def take_confirmed(self, now: float) -> StampedTransition | None:
        run_out_transition = self._run_out_transition
        if run_out_transition is None or now - run_out_transition.now < self._confirm_s:
            return None
        return self.take()

    def take(self) -> StampedTransition | None:
        """Confirmed by what happened next rather than by its window."""
        run_out_transition, self._run_out_transition = self._run_out_transition, None
        if run_out_transition is not None:
            journal.write(entries.RunOutConfirmed())
        return run_out_transition
