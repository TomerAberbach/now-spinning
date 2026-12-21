from __future__ import annotations

from dataclasses import dataclass, replace

from .. import journal
from ..journal import entries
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

    @property
    def presumed_rest(self) -> bool:
        """The gap and its resume are held, and only an identification of
        another track makes the gap a boundary."""
        held_gap = self._held_gap
        return isinstance(held_gap, _Arbitrating) and held_gap.presumed_rest

    @property
    def boundary_at(self) -> float | None:
        """Where the music after a gap presumed a boundary began, while an
        identification decides it."""
        held_gap = self._held_gap
        if not isinstance(held_gap, _Arbitrating) or held_gap.presumed_rest:
            return None
        return held_gap.music_since

    def hold(self, stamped: StampedTransition) -> None:
        assert self._held_gap is None
        self._held_gap = _Holding(stamped)
        journal.write(entries.GapHeld())

    def continue_hold(self) -> None:
        """The resume held with the gap is dropped."""
        held_gap = self._held_gap
        assert held_gap is not None
        self._held_gap = _Holding(held_gap.stamped, held_gap.music_since)
        journal.write(entries.GapContinued())

    def arbitrate(
        self, resume: StampedTransition, *, music_since: float, presumed_rest: bool
    ) -> None:
        held_gap = self._held_gap
        assert held_gap is not None
        first_music_since = held_gap.music_since
        self._held_gap = _Arbitrating(
            held_gap.stamped,
            resume,
            music_since=music_since if first_music_since is None else first_music_since,
            presumed_rest=presumed_rest,
        )
        journal.write(entries.GapArbitrating(presumed_rest=presumed_rest))

    def drop(self, *, held: bool = False) -> None:
        """``held`` records that an arbitration decided it."""
        self._held_gap = None
        journal.write(entries.GapDropped(held=held))

    async def settle(self, *, run_out: StampedTransition | None = None) -> None:
        """Announces the held gap. Drops it instead where it is presumed a rest."""
        if self.presumed_rest:
            self.drop(held=True)
            return
        await self.announce(run_out=run_out)

    async def announce(self, *, run_out: StampedTransition | None = None) -> None:
        """Announces the held gap, whatever it was presumed to be.

        A gap that led into ``run_out`` ended the side, and the record where
        the run-out did."""
        held_gap, self._held_gap = self._held_gap, None
        if held_gap is None:
            return
        resume = held_gap.resume if isinstance(held_gap, _Arbitrating) else None
        journal.write(entries.GapSettled(with_resume=resume is not None))
        stamped = held_gap.stamped
        if run_out is not None:
            stamped = replace(
                stamped,
                side_ended=run_out.side_ended,
                record_ended=run_out.record_ended,
            )
        await self._playback_reporter.emit(stamped)
        if resume is not None:
            await self._playback_reporter.emit(resume)


@dataclass(frozen=True)
class _Holding:
    """A gap the resume after it has yet to judge."""

    stamped: StampedTransition
    music_since: float | None = None
    """Where the first resume since the gap began, in a hold continued past it."""


@dataclass(frozen=True)
class _Arbitrating:
    """A gap and the resume after it, held while an identification decides
    whether the gap was a track boundary."""

    stamped: StampedTransition
    resume: StampedTransition
    music_since: float
    """Where the first resume since the gap began."""
    presumed_rest: bool


@dataclass(frozen=True)
class HeldRunOut:
    """Neither its window nor what followed has settled it yet."""

    stamped: StampedTransition


@dataclass(frozen=True)
class SettledRunOut:
    """Announced, and the needle is still in it."""


class RunOutHold:
    """The run-out the needle is in, from where it reached it to where it left."""

    def __init__(self):
        self._run_out: HeldRunOut | SettledRunOut | None = None

    @property
    def settled(self) -> bool:
        return isinstance(self._run_out, SettledRunOut)

    def hold(self, stamped: StampedTransition) -> None:
        self._run_out = HeldRunOut(stamped)
        journal.write(entries.RunOutHeld())

    def take_settled(self, now: float) -> StampedTransition | None:
        """The held transition, once its window settles it."""
        run_out = self._run_out
        if not isinstance(run_out, HeldRunOut) or (
            now - run_out.stamped.now < RUN_OUT_SETTLE_S
        ):
            return None
        self._run_out = SettledRunOut()
        journal.write(entries.RunOutSettled())
        return run_out.stamped

    def resume(self) -> HeldRunOut | SettledRunOut | None:
        """Music resumed out of the run-out, which drops one still held."""
        run_out, self._run_out = self._run_out, None
        if isinstance(run_out, HeldRunOut):
            journal.write(entries.RunOutDropped())
        return run_out

    def settle(self) -> StampedTransition | None:
        """The needle left the run-out quietly, which settles one still held
        and answers its transition."""
        run_out, self._run_out = self._run_out, None
        if not isinstance(run_out, HeldRunOut):
            return None
        journal.write(entries.RunOutSettled())
        return run_out.stamped


RUN_OUT_SETTLE_S = 12.0
"""Measured: a quiet fade that blips into run-out reverts within ~6 s, and a real
run-out lasts 16 s or more, until the needle lifts."""
