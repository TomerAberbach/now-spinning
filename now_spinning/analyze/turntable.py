from __future__ import annotations

import bisect
import math
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum, StrEnum, auto
from typing import Literal

from .. import journal
from ..audio.clips import UnmixedClip
from ..config import TurntableConfig
from ..journal import entries
from .audio_signal import AudioSignal, Classification, FloorAdoption


class TurntableState(StrEnum):
    IDLE = "idle"
    NEEDLE_DOWN = "needle_down"
    PLAYING = "playing"
    SILENCE = "silence"
    RUN_OUT = "run_out"
    STOPPED = "stopped"


@dataclass(frozen=True)
class SideExpectation:
    at_end_of_side: bool = False
    near_track_end: bool = False


@dataclass(frozen=True)
class TurntableTransition:
    """A transition into playing is an ``IntoPlaying``."""

    from_state: TurntableState
    to_state: TurntableState

    def __post_init__(self) -> None:
        if self.to_state is TurntableState.PLAYING and not isinstance(
            self, IntoPlaying
        ):
            raise ValueError("a transition into playing must be an IntoPlaying")


@dataclass(frozen=True, kw_only=True)
class IntoPlaying(TurntableTransition):
    to_state: TurntableState = field(default=TurntableState.PLAYING, init=False)
    music_since: float
    """On the time base: where the run of music that confirmed the transition began,
    a debounce before it."""
    at_the_floor: bool = False
    """Set only out of silence: the silence reached the noise floor for a while,
    so the needle was lifted rather than resting in a groove."""


@dataclass(frozen=True)
class TrackEndDensity:
    """The fractions of one window's blocks that were music and that were
    audible, near a track's end."""

    music: float
    audible: float

    @property
    def gap_distance(self) -> float:
        """At most 1 where both fractions are within a gap's bounds."""
        return max(
            self.music / _TRACK_END_MUSIC_MAX_FRACTION,
            self.audible / _AUDIBLE_MAX_FRACTION,
        )


class Turntable(ABC):
    state: TurntableState

    @property
    @abstractmethod
    def track_end_density(self) -> TrackEndDensity | None:
        """The window that came closest to a gap since the music last resumed,
        and None until a whole one near a track's end has played."""
        ...

    @abstractmethod
    def step(
        self,
        now: float,
        *,
        side_expectation: SideExpectation,
        before_journaled: Callable[[TurntableTransition], None],
    ) -> TurntableTransition | None:
        """Advance one block. At most one transition per step, or None.
        ``before_journaled`` receives the transition before its entry is
        written, so a playback's journal can open ahead of the needle drop."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> UnmixedClip: ...

    @abstractmethod
    def flush(self) -> None: ...


class TransitionRule(StrEnum):
    SUSTAINED_MUSIC = "sustained_music"
    SUSTAINED_SIGNAL = "sustained_signal"
    NO_MUSIC_IN_TIME = "no_music_in_time"
    QUIET_AFTER_ONSET = "quiet_after_onset"
    PLAYED_TOO_LONG = "played_too_long"
    NEAR_TRACK_END_DENSITY = "near_track_end_density"
    RUN_OUT_AFTER_LAST_TRACK = "run_out_after_last_track"
    TRUE_SILENCE_AFTER_LAST_TRACK = "true_silence_after_last_track"
    NO_MUSIC_IN_DEADBAND = "no_music_in_deadband"
    SUSTAINED_QUIET = "sustained_quiet"
    MUSIC_RESUMED = "music_resumed"
    RUN_OUT_AFTER_GAP = "run_out_after_gap"
    RUN_OUT_AFTER_LONG_SILENCE = "run_out_after_long_silence"
    TRUE_SILENCE_AFTER_GAP = "true_silence_after_gap"
    RUN_OUT_ENDED = "run_out_ended"
    QUIET_AFTER_STOP = "quiet_after_stop"


@dataclass(frozen=True)
class _Concluded:
    transition: TurntableTransition
    rule: TransitionRule


class _Rejected(Enum):
    """Why idle is refusing audio that never went quiet. ``SIGNAL`` is sound
    that never became music, and music clears it. ``MUSIC`` outlasted any side,
    and only quiet clears it.
    """

    SIGNAL = auto()
    MUSIC = auto()


class SignalTurntable(Turntable):
    def __init__(
        self,
        turntable_config: TurntableConfig,
        audio_signal: AudioSignal,
        *,
        initial_state: TurntableState = TurntableState.IDLE,
    ):
        self._turntable_config = turntable_config
        self._audio_signal = audio_signal
        self.state = initial_state
        self._signal_time = _SignalTime()
        self._music_clock = _MusicClock(turntable_config)
        self._in_state: _InState | None = None
        self._sound_at: float | None = None
        self._adoption_journaled: FloorAdoption | None = None

    @property
    def track_end_density(self) -> TrackEndDensity | None:
        return None if self._in_state is None else self._in_state.track_end_density

    def step(
        self,
        now: float,
        *,
        side_expectation: SideExpectation,
        before_journaled: Callable[[TurntableTransition], None],
    ) -> TurntableTransition | None:
        # Every rule runs on signal time, so no signal neither ends a state nor
        # counts toward one.
        classification = self._audio_signal.classify(
            now, adoption=self._adoption(self._signal_time.peek(now))
        )
        signal_now = self._signal_time.at(now, signal=not classification.no_signal)
        if signal_now is None:
            return None
        if not classification.quiet:
            self._sound_at = signal_now
        in_state = self._in_state
        if in_state is None:
            # The initial state is entered at the first step, as ``_to``
            # enters every other.
            in_state = self._in_state = _InState(signal_now, self._turntable_config)
        concluded = self._advance(
            in_state, classification, signal_now, side_expectation
        )
        if concluded is None:
            return None
        before_journaled(concluded.transition)
        journal.write(
            entries.TurntableTransitioned(
                from_state=concluded.transition.from_state.value,
                to_state=concluded.transition.to_state.value,
                level_dbfs=classification.level_dbfs,
                floor=classification.floor_dbfs,
                rule=concluded.rule,
            )
        )
        return concluded.transition

    def _adoption(self, now: float) -> FloorAdoption:
        """Journals each change, which the level trace's floor cannot show."""
        adoption = self._adoption_in_state(now)
        if adoption is not self._adoption_journaled:
            self._adoption_journaled = adoption
            journal.write(entries.FloorAdoptionChanged(adoption=adoption.name.lower()))
        return adoption

    def _adoption_in_state(self, now: float) -> FloorAdoption:
        match self.state:
            case TurntableState.RUN_OUT:
                # A lifted needle's residual noise must become the floor, or
                # the run-out never reads as silence and never returns to idle.
                return FloorAdoption.ANY
            case TurntableState.IDLE | TurntableState.STOPPED:
                # A needle lowered into a lead-in groove lands with a sound,
                # then plays groove noise as quiet as a lifted needle's, for as
                # long as needle_down waits for music.
                if (
                    self._sound_at is not None
                    and now - self._sound_at < self._turntable_config.max_needle_down_s
                ):
                    return FloorAdoption.QUIETER
                return FloorAdoption.ANY
            case _:
                return FloorAdoption.NONE

    def _advance(
        self,
        in_state: _InState,
        classification: Classification,
        now: float,
        side_expectation: SideExpectation,
    ) -> _Concluded | None:
        match self.state:
            case TurntableState.IDLE:
                return self._step_idle(in_state, classification, now)
            case TurntableState.NEEDLE_DOWN:
                return self._step_needle_down(in_state, classification, now)
            case TurntableState.PLAYING:
                return self._step_playing(
                    in_state,
                    classification,
                    now,
                    side_expectation.at_end_of_side,
                    side_expectation.near_track_end,
                )
            case TurntableState.SILENCE:
                return self._step_silence(
                    in_state, classification, now, side_expectation.at_end_of_side
                )
            case TurntableState.RUN_OUT:
                return self._step_run_out(in_state, classification, now)
            case TurntableState.STOPPED:
                return self._step_stopped(in_state, classification, now)

    def _step_idle(
        self, in_state: _InState, classification: Classification, now: float
    ) -> _Concluded | None:
        if classification.quiet:
            in_state.needle_drop_timer.reset()
            in_state.rejected = None
            return None
        if in_state.rejected is _Rejected.MUSIC:
            return None
        if in_state.rejected is _Rejected.SIGNAL:
            if self._music_clock.update(classification, now) is not None:
                return self._to(
                    TurntableState.NEEDLE_DOWN,
                    now,
                    TransitionRule.SUSTAINED_MUSIC,
                )
            return None
        if (
            in_state.needle_drop_timer.elapsed(now)
            >= self._turntable_config.min_needle_down_signal_s
        ):
            return self._to(
                TurntableState.NEEDLE_DOWN,
                now,
                TransitionRule.SUSTAINED_SIGNAL,
            )
        return None

    def _step_needle_down(
        self, in_state: _InState, classification: Classification, now: float
    ) -> _Concluded | None:
        turntable_config = self._turntable_config
        onset_at = self._music_clock.update(classification, now)
        if onset_at is not None:
            return self._into_playing(
                in_state, onset_at, now, TransitionRule.SUSTAINED_MUSIC
            )
        if not classification.quiet:
            in_state.quiet_timer.reset()
            if in_state.elapsed(now) >= turntable_config.max_needle_down_s:
                return self._to(
                    TurntableState.IDLE,
                    now,
                    TransitionRule.NO_MUSIC_IN_TIME,
                    rejected=_Rejected.SIGNAL,
                )
        elif in_state.quiet_timer.elapsed(now) >= turntable_config.min_idle_silence_s:
            return self._to(TurntableState.IDLE, now, TransitionRule.QUIET_AFTER_ONSET)
        return None

    def _step_playing(
        self,
        in_state: _InState,
        classification: Classification,
        now: float,
        at_end_of_side: bool,
        near_track_end: bool,
    ) -> _Concluded | None:
        turntable_config = self._turntable_config
        if in_state.elapsed(now) >= turntable_config.max_playing_s:
            return self._to(
                TurntableState.IDLE,
                now,
                TransitionRule.PLAYED_TOO_LONG,
                rejected=_Rejected.MUSIC,
            )
        in_state.audible_density.count(classification.audible, now)
        in_state.floor_tail.count(classification.off_the_floor, now)
        if self._collapsed_near_track_end(
            in_state,
            classification,
            now,
            watching=near_track_end and not at_end_of_side,
        ):
            return self._to(
                TurntableState.SILENCE,
                now,
                TransitionRule.NEAR_TRACK_END_DENSITY,
            )
        if classification.music:
            self._music_clock.mark_music(now)
            in_state.quiet_timer.reset()
            return None
        if at_end_of_side:
            # The audible bound holds for the true-silence exit too: a long
            # decrescendo sits in the deadband, which the quiet timer counts,
            # and one dip below the floor would end the side mid-orchestra.
            quiet_elapsed = in_state.quiet_timer.elapsed(now)
            if (
                quiet_elapsed >= turntable_config.min_run_out_silence_s
                and classification.above_floor
                and in_state.audible_density.fraction() <= _AUDIBLE_MAX_FRACTION
            ):
                return self._to(
                    TurntableState.RUN_OUT,
                    now,
                    TransitionRule.RUN_OUT_AFTER_LAST_TRACK,
                )
            if (
                quiet_elapsed >= turntable_config.min_idle_silence_s
                and _tail_at_the_floor(in_state.floor_tail, now)
                and in_state.audible_density.fraction() <= _AUDIBLE_MAX_FRACTION
            ):
                return self._to(
                    TurntableState.STOPPED,
                    now,
                    TransitionRule.TRUE_SILENCE_AFTER_LAST_TRACK,
                )
            return None
        if not classification.quiet:
            if (
                self._music_clock.music_absent_for(now)
                >= turntable_config.max_gap_silence_s
                and in_state.audible_density.fraction() <= _AUDIBLE_MAX_FRACTION
            ):
                return self._to(
                    TurntableState.SILENCE,
                    now,
                    TransitionRule.NO_MUSIC_IN_DEADBAND,
                )
            in_state.quiet_timer.reset()
            return None
        if in_state.quiet_timer.elapsed(now) >= turntable_config.min_gap_silence_s:
            return self._to(TurntableState.SILENCE, now, TransitionRule.SUSTAINED_QUIET)
        return None

    def _collapsed_near_track_end(
        self,
        in_state: _InState,
        classification: Classification,
        now: float,
        *,
        watching: bool,
    ) -> bool:
        """Whether the music near a track's end has fallen to a gap's density.
        The meters count only while ``watching``, and restart when it stops."""
        if not watching:
            in_state.end_gap_density.reset()
            in_state.end_audible_density.reset()
            in_state.track_end_density = None
            return False
        in_state.end_gap_density.count(classification.music, now)
        in_state.end_audible_density.count(classification.audible, now)
        if not in_state.end_gap_density.full(now):
            return False
        density = TrackEndDensity(
            music=in_state.end_gap_density.fraction(),
            audible=in_state.end_audible_density.fraction(),
        )
        closest = in_state.track_end_density
        if closest is None or density.gap_distance < closest.gap_distance:
            in_state.track_end_density = density
        return density.gap_distance <= 1

    def _step_silence(
        self,
        in_state: _InState,
        classification: Classification,
        now: float,
        at_end_of_side: bool,
    ) -> _Concluded | None:
        turntable_config = self._turntable_config
        in_state.audible_clock.update(classification, now)
        in_state.measure_time_at_the_floor(classification, now)
        in_state.floor_tail.count(classification.off_the_floor, now)
        onset_at = self._music_clock.update(classification, now)
        if onset_at is not None:
            return self._into_playing(
                in_state, onset_at, now, TransitionRule.MUSIC_RESUMED
            )
        if classification.music:
            # A loud block short of the music debounce is left out of the
            # off-the-floor fractions, and no rule below concludes on one.
            return None
        in_state.gap_meter.count(classification.off_the_floor)
        in_state.run_out_density.count(classification.off_the_floor, now)
        quiet_elapsed = in_state.elapsed(now)
        if quiet_elapsed < turntable_config.max_gap_silence_s:
            return None
        # Over the last stretch as long as the rule waits, so a needle lifted
        # earlier in the silence is not a run-out by one click after it.
        if (
            at_end_of_side
            and quiet_elapsed >= turntable_config.min_run_out_silence_s
            and in_state.run_out_density.fraction() >= _SURFACE_NOISE_MIN_FRACTION
        ):
            return self._to(
                TurntableState.RUN_OUT, now, TransitionRule.RUN_OUT_AFTER_GAP
            )
        # A whole window at a time, and the window restarts: a needle lifted
        # after a stretch off the floor is still seen, while one block at the floor
        # right after a restart is a fraction of nothing.
        off_the_floor = in_state.gap_meter.fraction(
            now, turntable_config.min_idle_silence_s
        )
        if off_the_floor is None:
            return None
        lifted = off_the_floor < _SURFACE_NOISE_MIN_FRACTION
        # A window mostly at the floor whose tail is not is the next track's
        # faint intro arriving, or a click, so the window stays open and each
        # block after it is judged again. An intro fills half the window by the
        # time it has run twice its length, so past that what keeps the tail
        # off the floor is noise, and the window is judged on its fraction
        # alone.
        if (
            lifted
            and not _tail_at_the_floor(in_state.floor_tail, now)
            and in_state.gap_meter.ran(now) < 2 * turntable_config.min_idle_silence_s
        ):
            return None
        _close_window(in_state, classification, now, off_the_floor)
        if lifted:
            return self._to(
                TurntableState.STOPPED,
                now,
                TransitionRule.TRUE_SILENCE_AFTER_GAP,
            )
        # Surface noise this long is the needle circling a run-out the playhead
        # did not expect: nothing identified the side, or its last track was
        # published longer than it plays. Without this the state lasts until
        # the needle lifts, because the floor adopts nothing in silence.
        if quiet_elapsed >= turntable_config.max_silence_s:
            return self._to(
                TurntableState.RUN_OUT,
                now,
                TransitionRule.RUN_OUT_AFTER_LONG_SILENCE,
            )
        return None

    def _step_run_out(
        self, in_state: _InState, classification: Classification, now: float
    ) -> _Concluded | None:
        onset_at = self._music_clock.update(classification, now)
        if onset_at is not None:
            return self._into_playing(
                in_state, onset_at, now, TransitionRule.MUSIC_RESUMED
            )
        in_state.gap_meter.count(classification.off_the_floor)
        off_the_floor = in_state.gap_meter.fraction(
            now, self._turntable_config.min_idle_silence_s
        )
        if off_the_floor is None:
            return None
        _close_window(in_state, classification, now, off_the_floor)
        if off_the_floor <= _TRUE_SILENCE_MAX_FRACTION:
            return self._to(TurntableState.IDLE, now, TransitionRule.RUN_OUT_ENDED)
        return None

    def _step_stopped(
        self, in_state: _InState, classification: Classification, now: float
    ) -> _Concluded | None:
        turntable_config = self._turntable_config
        if not classification.quiet:
            if (
                in_state.needle_drop_timer.elapsed(now)
                >= turntable_config.min_needle_down_signal_s
            ):
                return self._to(
                    TurntableState.NEEDLE_DOWN,
                    now,
                    TransitionRule.SUSTAINED_SIGNAL,
                )
            return None
        in_state.needle_drop_timer.reset()
        if in_state.elapsed(now) >= turntable_config.min_idle_silence_s:
            return self._to(TurntableState.IDLE, now, TransitionRule.QUIET_AFTER_STOP)
        return None

    def _to(
        self,
        to_state: _NotPlaying,
        now: float,
        rule: TransitionRule,
        *,
        rejected: _Rejected | None = None,
    ) -> _Concluded:
        """``rejected`` is what idle is refusing from here on, and only a
        transition into idle reads it."""
        return self._enter(
            TurntableTransition(from_state=self.state, to_state=to_state),
            now,
            rule,
            rejected=rejected,
        )

    def _into_playing(
        self,
        in_state: _InState,
        onset_at: float,
        now: float,
        rule: TransitionRule,
    ) -> _Concluded:
        return self._enter(
            IntoPlaying(
                from_state=self.state,
                music_since=self._signal_time.on_time_base(
                    self._music_since(in_state, onset_at)
                ),
                at_the_floor=in_state.at_the_floor,
            ),
            now,
            rule,
        )

    def _enter(
        self,
        transition: TurntableTransition,
        now: float,
        rule: TransitionRule,
        *,
        rejected: _Rejected | None = None,
    ) -> _Concluded:
        to_state = transition.to_state
        self.state = to_state
        self._in_state = _InState(now, self._turntable_config, rejected=rejected)
        # The music that took a rejected signal into needle_down is the same
        # debounce needle_down finishes, so it is not paid for twice.
        if not (
            to_state is TurntableState.NEEDLE_DOWN
            and rule is TransitionRule.SUSTAINED_MUSIC
        ):
            self._music_clock.forget_debounce()
        return _Concluded(transition, rule)

    def _music_since(self, in_state: _InState, onset_at: float) -> float:
        """Music resuming out of silence began with the faint intro before it,
        where one ran unbroken into the music, and no further back than an
        intro runs."""
        audible_since = in_state.audible_clock.since
        if self.state is not TurntableState.SILENCE or audible_since is None:
            return onset_at
        return max(audible_since, onset_at - _MAX_FAINT_INTRO_S)

    def clip(self, seconds: float) -> UnmixedClip:
        return self._audio_signal.clip(seconds)

    def flush(self) -> None:
        self._audio_signal.flush()


def _close_window(
    in_state: _InState, classification: Classification, now: float, off_the_floor: float
) -> None:
    journal.write(
        entries.TurntableWindowClosed(
            off_the_floor=off_the_floor, level_dbfs=classification.level_dbfs
        )
    )
    in_state.gap_meter.restart(now)


_NotPlaying = Literal[
    TurntableState.IDLE,
    TurntableState.NEEDLE_DOWN,
    TurntableState.SILENCE,
    TurntableState.RUN_OUT,
    TurntableState.STOPPED,
]
"""``playing`` is entered through ``_into_playing``, with the onset of its music."""


def _tail_at_the_floor(floor_tail: _RollingDensity, now: float) -> bool:
    """The last ``_FLOOR_TAIL_S`` at the floor but for a click. A needle lifted
    reads at the floor, so a tail with sound in it is a faint intro or a groove,
    whatever came before it."""
    return floor_tail.full(now) and floor_tail.fraction() <= _TRUE_SILENCE_MAX_FRACTION


_FLOOR_TAIL_S = 1.0
"""Long enough that one click leaves the tail at the floor, and short enough that a
faint intro fills it within a second of arriving."""


class _SignalTime:
    """The time base with each run of blocks with no signal cut out. Past
    ``_MAX_NO_SIGNAL_S`` of a run the cutting stops, and the zeros count as quiet
    like any other block."""

    def __init__(self) -> None:
        self._last_now: float | None = None
        self._no_signal_since: float | None = None
        self._cut_s = 0.0
        # The signal time from which each total cut applies, oldest first.
        self._cuts: list[tuple[float, float]] = [(-math.inf, 0.0)]

    def at(self, now: float, *, signal: bool) -> float | None:
        """None while no signal stops the clock."""
        elapsed = 0.0 if self._last_now is None else now - self._last_now
        self._last_now = now
        if self._stops_the_clock(now, signal=signal):
            self._cut_s += elapsed
            return None
        signal_now = self.peek(now)
        if self._cuts[-1][1] != self._cut_s:
            self._cuts.append((signal_now, self._cut_s))
        return signal_now

    def _stops_the_clock(self, now: float, *, signal: bool) -> bool:
        if signal:
            self._no_signal_since = None
            return False
        if self._no_signal_since is None:
            self._no_signal_since = now
        return now - self._no_signal_since < _MAX_NO_SIGNAL_S

    def peek(self, now: float) -> float:
        """The signal time of the block at ``now``, should it have signal. A run
        with none holds it still."""
        return now - self._cut_s

    def on_time_base(self, signal_t: float) -> float:
        """For a moment that had signal, so it falls between runs with none."""
        index = bisect.bisect_right(self._cuts, signal_t, key=lambda cut: cut[0])
        return signal_t + self._cuts[index - 1][1]


_MAX_NO_SIGNAL_S = 5.0
"""A source fails for a few blocks at a time. One that goes on delivering zeros past
this has gone quiet, and the rules must judge it."""


class _InState:
    """What a state holds from the moment it is entered. The music clock and
    the signal time outlast a transition, so they are kept apart."""

    def __init__(
        self,
        since: float,
        turntable_config: TurntableConfig,
        *,
        rejected: _Rejected | None = None,
    ):
        self.since = since
        self.rejected = rejected
        self.needle_drop_timer = _Timer()
        self.quiet_timer = _Timer()
        self.floor_timer = _Timer()
        self.at_the_floor = False
        self.audible_clock = _AudibleClock(turntable_config)
        self.gap_meter = _DensityMeter(since)
        self.run_out_density = _RollingDensity(turntable_config.min_run_out_silence_s)
        self.end_gap_density = _RollingDensity(_TRACK_END_GAP_WINDOW)
        # Not ``audible_density``: its wider window still holds the music from
        # before the collapse.
        self.end_audible_density = _RollingDensity(_TRACK_END_GAP_WINDOW)
        self.track_end_density: TrackEndDensity | None = None
        self.audible_density = _RollingDensity(turntable_config.max_gap_silence_s)
        self.floor_tail = _RollingDensity(_FLOOR_TAIL_S)

    def elapsed(self, now: float) -> float:
        return now - self.since

    def measure_time_at_the_floor(
        self, classification: Classification, now: float
    ) -> None:
        floor_dbfs = classification.floor_dbfs
        if (
            not classification.quiet
            or floor_dbfs is None
            or classification.level_dbfs > floor_dbfs + _AT_THE_FLOOR_DB
        ):
            self.floor_timer.reset()
            return
        if self.floor_timer.elapsed(now) >= _MIN_AT_THE_FLOOR_S:
            self.at_the_floor = True


class _Timer:
    def __init__(self):
        self._since: float | None = None

    def elapsed(self, now: float) -> float:
        if self._since is None:
            self._since = now
        return now - self._since

    def reset(self) -> None:
        self._since = None


class _MusicClock:
    """The music debounce, and when music was last heard."""

    def __init__(self, turntable_config: TurntableConfig):
        self._turntable_config = turntable_config
        self._since: float | None = None
        self._last_at: float | None = None

    def update(self, classification: Classification, now: float) -> float | None:
        """Where the music began, once it has held ``min_playing_music_s``,
        dips shorter than ``max_music_dip_s`` allowed. None before."""
        if classification.quiet:
            self.reset()
            return None
        stale = (
            self._last_at is not None
            and now - self._last_at > self._turntable_config.max_music_dip_s
        )
        if not classification.music:
            if stale:
                self.reset()
            return None
        since = self._since
        if since is None or stale:
            since = self._since = now
        self._last_at = now
        if now - since < self._turntable_config.min_playing_music_s:
            return None
        return since

    def reset(self) -> None:
        self.forget_debounce()
        self._last_at = None

    def forget_debounce(self) -> None:
        """Discards the music being debounced and keeps when music was last
        heard, which no state change makes untrue."""
        self._since = None

    def mark_music(self, now: float) -> None:
        self._last_at = now

    def music_absent_for(self, now: float) -> float:
        if self._last_at is None:
            return 0.0
        return now - self._last_at


class _AudibleClock:
    """When the run of audible blocks now sounding began, so a faint intro
    rising into the music is one run. A dip into groove noise shorter than
    ``max_music_dip_s`` continues the run. Only a run that began after a
    quiet block counts: until the gap goes quiet, what is audible may be the
    tail of the track before."""

    def __init__(self, turntable_config: TurntableConfig):
        self._turntable_config = turntable_config
        self._since: float | None = None
        self._last_at: float | None = None
        self._quiet_seen = False

    def update(self, classification: Classification, now: float) -> None:
        if classification.quiet:
            self._end_run()
            self._quiet_seen = True
            return
        if not classification.audible:
            if (
                self._last_at is not None
                and now - self._last_at > self._turntable_config.max_music_dip_s
            ):
                self._end_run()
            return
        if self._since is None and self._quiet_seen:
            self._since = now
        self._last_at = now

    def _end_run(self) -> None:
        self._since = None
        self._last_at = None

    @property
    def since(self) -> float | None:
        return self._since


class _DensityMeter:
    def __init__(self, now: float):
        self.restart(now)

    def count(self, hit: bool) -> None:
        self._blocks += 1
        if hit:
            self._hits += 1

    def fraction(self, now: float, window_s: float) -> float | None:
        """None until the window has run ``window_s``, then its fraction. Only
        a whole window has a fraction, and it runs on until ``restart``."""
        if self.ran(now) < window_s:
            return None
        return self._hits / self._blocks if self._blocks else 0.0

    def ran(self, now: float) -> float:
        return now - self._window_start

    def restart(self, now: float) -> None:
        self._blocks = 0
        self._hits = 0
        self._window_start = now


class _RollingDensity:
    """Held in whole milliseconds: ``now`` accumulates a block at a time, and
    compared as floats a block fell in or out of the window by how far along the
    time base it was, so one gap replayed two ways."""

    def __init__(self, window_s: float):
        self._window_ms = _ms(window_s)
        self._full_ms = self._window_ms * 9 // 10
        self._entries: deque[tuple[int, bool]] = deque()
        self._hits = 0

    def count(self, hit: bool, now: float) -> None:
        now_ms = _ms(now)
        self._entries.append((now_ms, hit))
        self._hits += hit
        # Half-open.
        while self._entries and now_ms - self._entries[0][0] >= self._window_ms:
            self._hits -= self._entries.popleft()[1]

    def full(self, now: float) -> bool:
        return bool(self._entries) and _ms(now) - self._entries[0][0] >= self._full_ms

    def fraction(self) -> float:
        if not self._entries:
            return 0.0
        return self._hits / len(self._entries)

    def reset(self) -> None:
        self._entries.clear()
        self._hits = 0


def _ms(seconds: float) -> int:
    return round(seconds * 1000)


_MIN_AT_THE_FLOOR_S = 1.0
"""Long enough that one block between grooves at the floor is not a lift."""

_AT_THE_FLOOR_DB = 2.5
"""Tighter than ``noise_floor_margin_db``. A floor adopted in a run-out sits near
groove noise, and gaps on a quiet pressing have measured 3.4 dB above it, while a
lifted needle has measured within 1.7 dB."""

_MAX_FAINT_INTRO_S = 20.0
"""Longer than any intro faint enough to stay under the music bound, and short enough
that faint music lingering through a long gap cannot date the next track far back."""

_TRACK_END_GAP_WINDOW = 2.2
_TRACK_END_MUSIC_MAX_FRACTION = 0.08
"""Measured: gaps run at most ~0.04 music density, quiet endings still playing at least
~0.2. Set near the gap side so a soft tail is not read as a gap."""

_AUDIBLE_MAX_FRACTION = 0.2
"""Measured: quiet passages keep at least ~0.25 of blocks above the groove-noise bound,
while gaps and run-out grooves, clicks included, stay at or under ~0.15."""

_SURFACE_NOISE_MIN_FRACTION = 0.5
_TRUE_SILENCE_MAX_FRACTION = 0.2
