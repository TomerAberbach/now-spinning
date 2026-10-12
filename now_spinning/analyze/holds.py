from __future__ import annotations

from dataclasses import dataclass, replace

from .. import journal
from ..journal import entries
from .identify_scheduler import PendingIdentify
from .playback_reporter import PlaybackReporter, StampedTransition


class GapHold:
    def __init__(self, playback_reporter: PlaybackReporter):
        self._playback_reporter = playback_reporter
        self._held_gap: _Holding | _Arbitrating | None = None

    @property
    def holding(self) -> bool:
        return self._held_gap is not None

    @property
    def arbitrating_since(self) -> float | None:
        """Where the held gap began, while the resume after it is held too."""
        held_gap = self._held_gap
        return held_gap.stamped.now if isinstance(held_gap, _Arbitrating) else None

    def hold(
        self, stamped: StampedTransition, interrupted_identify: PendingIdentify | None
    ) -> None:
        assert self._held_gap is None
        self._held_gap = _Holding(stamped, interrupted_identify)
        journal.write(entries.GapHeld())

    def continue_hold(self) -> None:
        """The resume held with the gap is dropped, and nothing is interrupted,
        or each flap of a very quiet next track would re-defer the arbitrating
        identification."""
        held_gap = self._held_gap
        assert held_gap is not None
        if isinstance(held_gap, _Arbitrating):
            self._held_gap = _Holding(held_gap.stamped, interrupted_identify=None)
        journal.write(entries.GapContinued())

    def take_interrupted(self) -> PendingIdentify | None:
        held_gap = self._held_gap
        if not isinstance(held_gap, _Holding):
            return None
        self._held_gap = _Holding(held_gap.stamped, interrupted_identify=None)
        return held_gap.interrupted_identify

    def arbitrate(self, resume: StampedTransition) -> None:
        assert self._held_gap is not None
        self._held_gap = _Arbitrating(self._held_gap.stamped, resume)
        journal.write(entries.GapArbitrating())

    def drop(self, *, held: bool = False) -> None:
        """``held`` records that an arbitration decided it."""
        self._held_gap = None
        journal.write(entries.GapDropped(held=held))

    async def flush(self, *, ends_side: bool = False) -> None:
        held_gap, self._held_gap = self._held_gap, None
        if held_gap is None:
            return
        resume = held_gap.resume if isinstance(held_gap, _Arbitrating) else None
        journal.write(entries.GapFlushed(with_resume=resume is not None))
        stamped = held_gap.stamped
        if ends_side:
            stamped = replace(stamped, side_ended=True)
        await self._playback_reporter.emit(stamped)
        if resume is not None:
            await self._playback_reporter.emit(resume)


@dataclass(frozen=True)
class _Holding:
    """A gap the resume after it has yet to judge."""

    stamped: StampedTransition
    interrupted_identify: PendingIdentify | None


@dataclass(frozen=True)
class _Arbitrating:
    """A gap and the resume after it, held while an identification decides
    whether the gap was a track boundary."""

    stamped: StampedTransition
    resume: StampedTransition


@dataclass(frozen=True)
class HeldRunOut:
    """Neither its window nor what followed has confirmed it yet."""

    stamped: StampedTransition


@dataclass(frozen=True)
class ConfirmedRunOut:
    """Announced, and the needle is still in it."""

    stamped: StampedTransition


class RunOutHold:
    """The run-out the needle is in, from where it reached it to where it left."""

    def __init__(self):
        self._run_out: HeldRunOut | ConfirmedRunOut | None = None

    @property
    def confirmed(self) -> bool:
        return isinstance(self._run_out, ConfirmedRunOut)

    def hold(self, stamped: StampedTransition) -> None:
        self._run_out = HeldRunOut(stamped)
        journal.write(entries.RunOutHeld())

    def take_confirmed(self, now: float) -> StampedTransition | None:
        """The held transition, once its window confirms it."""
        run_out = self._run_out
        if not isinstance(run_out, HeldRunOut) or (
            now - run_out.stamped.now < RUN_OUT_CONFIRM_S
        ):
            return None
        self._run_out = ConfirmedRunOut(run_out.stamped)
        journal.write(entries.RunOutConfirmed())
        return run_out.stamped

    def resume(self) -> HeldRunOut | ConfirmedRunOut | None:
        """Music resumed out of the run-out, which drops one still held."""
        run_out, self._run_out = self._run_out, None
        if isinstance(run_out, HeldRunOut):
            journal.write(entries.RunOutDropped())
        return run_out

    def settle(self) -> StampedTransition | None:
        """The needle left the run-out quietly, which confirms one still held
        and answers its transition."""
        run_out, self._run_out = self._run_out, None
        if not isinstance(run_out, HeldRunOut):
            return None
        journal.write(entries.RunOutConfirmed())
        return run_out.stamped


RUN_OUT_CONFIRM_S = 12.0
"""Measured: a quiet fade that blips into run-out reverts within ~6 s, and a real
run-out lasts 16 s or more, until the needle lifts."""
