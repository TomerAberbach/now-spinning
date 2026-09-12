from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from enum import Enum, StrEnum, auto

from .. import journal
from ..audio.clips import Clip
from ..config import TurntableConfig
from ..journal import entries
from .audio_signal import AudioSignal, Classification


class TurntableState(StrEnum):
    IDLE = "idle"
    NEEDLE_DOWN = "needle_down"
    PLAYING = "playing"
    SILENCE = "silence"
    RUN_OUT_GROOVE = "run_out_groove"
    STOPPED = "stopped"


@dataclass(frozen=True)
class TurntableTransition:
    """``music_since`` is on the time base and set only into ``playing``: where
    the run of music that confirmed it began, a debounce before the transition.
    """

    prev: TurntableState
    next: TurntableState
    music_since: float | None = None


@dataclass(frozen=True)
class _Concluded:
    transition: TurntableTransition
    rule: str


# run_out_groove learns too: a lifted needle's residual noise must become the
# floor, or the run-out never reads as silence and never settles to idle.
_FLOOR_LEARN_STATES = {
    TurntableState.IDLE,
    TurntableState.STOPPED,
    TurntableState.RUN_OUT_GROOVE,
}

_SURFACE_NOISE_MIN_FRACTION = 0.5
_TRUE_SILENCE_MAX_FRACTION = 0.2

_TRACK_END_GAP_WINDOW = 2.5
# Measured: gaps run at most ~0.04 music density, quiet endings still playing
# at least ~0.2. Set near the gap side so a soft tail is not read as a gap.
_TRACK_END_MUSIC_MAX_FRACTION = 0.08

# Measured: quiet passages keep at least ~0.25 of blocks above the groove-noise
# bound, while gaps and run-out grooves, clicks included, stay at or under ~0.15.
_QUIET_MUSIC_MAX_FRACTION = 0.2


class _Rejected(Enum):
    """Why idle is refusing an input that never went quiet. ``SIGNAL`` is sound
    that never became music, and music clears it. ``MUSIC`` outlasted any side,
    and only quiet clears it.
    """

    SIGNAL = auto()
    MUSIC = auto()


class _DensityMeter:
    def __init__(self):
        self.restart(None)

    def restart(self, now: float | None) -> None:
        self._blocks = 0
        self._hits = 0
        self._window_start = now

    def count(self, hit: bool, now: float) -> None:
        if self._window_start is None:
            self._window_start = now
        self._blocks += 1
        if hit:
            self._hits += 1

    def fraction(self) -> float:
        return self._hits / self._blocks if self._blocks else 0.0

    def settled(self, now: float, window_s: float) -> float | None:
        """None until the window has run ``window_s``, then its fraction, and
        the next window starts."""
        if self._window_start is None or now - self._window_start < window_s:
            return None
        fraction = self.fraction()
        self.restart(now)
        return fraction


class _RollingDensity:
    def __init__(self, window_s: float):
        self._window_s = window_s
        self._entries: deque[tuple[float, bool]] = deque()

    def count(self, hit: bool, now: float) -> None:
        self._entries.append((now, hit))
        # Half-open window, compared in whole milliseconds: ``now`` accumulates a
        # block at a time, and compared as floats the oldest block fell in or out
        # by how far into the record it was, so one gap replayed at two densities.
        window_ms = round(self._window_s * 1000)
        while self._entries and round((now - self._entries[0][0]) * 1000) >= window_ms:
            self._entries.popleft()

    def full(self, now: float) -> bool:
        return bool(self._entries) and self._entries[0][0] <= now - self._window_s * 0.9

    def fraction(self) -> float:
        if not self._entries:
            return 0.0
        return sum(hit for _, hit in self._entries) / len(self._entries)

    def reset(self) -> None:
        self._entries.clear()


@dataclass(frozen=True)
class SideExpectation:
    at_end_of_side: bool = False
    near_track_end: bool = False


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
    def __init__(self, config: TurntableConfig):
        self._config = config
        self._since: float | None = None
        self._last_at: float | None = None

    def update(self, classification: Classification, now: float) -> bool:
        """True once music has held ``min_playing_music_s``, dips shorter than
        ``max_music_gap_s`` allowed."""
        if classification.quiet:
            self.reset()
            return False
        stale = (
            self._last_at is not None
            and now - self._last_at > self._config.max_music_gap_s
        )
        if not classification.music:
            if stale:
                self.reset()
            return False
        if self._since is None or stale:
            self._since = now
        self._last_at = now
        return now - self._since >= self._config.min_playing_music_s

    @property
    def onset_at(self) -> float | None:
        return self._since

    def mark_music(self, now: float) -> None:
        self._last_at = now

    def music_absent_for(self, now: float) -> float:
        if self._last_at is None:
            return 0.0
        return now - self._last_at

    def reset(self) -> None:
        self._since = None
        self._last_at = None


class Turntable(ABC):
    state: TurntableState

    @abstractmethod
    def step(
        self, now: float, *, expect: SideExpectation
    ) -> TurntableTransition | None:
        """Advance one block. At most one transition per step, or None."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> Clip: ...

    @abstractmethod
    def flush(self) -> None: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...


class SignalTurntable(Turntable):
    def __init__(
        self,
        config: TurntableConfig,
        signal: AudioSignal,
        *,
        initial: TurntableState = TurntableState.IDLE,
    ):
        self._config = config
        self._signal = signal
        self.state = initial
        self._state_since: float | None = None
        self._onset = _Timer()
        self._quiet = _Timer()
        self._music = _MusicClock(config)
        self._gap = _DensityMeter()
        self._end_gap = _RollingDensity(_TRACK_END_GAP_WINDOW)
        # Not ``_quiet_music``: its wider window still holds the music from
        # before the collapse.
        self._end_quiet_music = _RollingDensity(_TRACK_END_GAP_WINDOW)
        self._quiet_music = _RollingDensity(config.max_gap_silence_s)
        self._rejected: _Rejected | None = None

    def step(
        self, now: float, *, expect: SideExpectation
    ) -> TurntableTransition | None:
        if self._state_since is None:
            self._state_since = now

        classification = self._signal.observe(
            now, learning=self.state in _FLOOR_LEARN_STATES
        )
        concluded = self._advance(classification, now, expect)
        if concluded is None:
            return None
        journal.write(
            entries.TurntableTransitioned(
                prev=concluded.transition.prev.value,
                next=concluded.transition.next.value,
                level_dbfs=classification.level_dbfs,
                floor=classification.floor_dbfs,
                rule=concluded.rule,
            )
        )
        return concluded.transition

    def _advance(
        self, classification: Classification, now: float, expect: SideExpectation
    ) -> _Concluded | None:
        if self.state is TurntableState.IDLE:
            return self._step_idle(classification, now)
        if self.state is TurntableState.NEEDLE_DOWN:
            return self._step_needle_down(classification, now)
        if self.state is TurntableState.PLAYING:
            return self._step_playing(
                classification, now, expect.at_end_of_side, expect.near_track_end
            )
        if self.state is TurntableState.SILENCE:
            return self._step_silence(classification, now, expect.at_end_of_side)
        if self.state is TurntableState.RUN_OUT_GROOVE:
            return self._step_run_out_groove(classification, now)
        if self.state is TurntableState.STOPPED:
            return self._step_stopped(classification, now)
        return None

    def _step_idle(
        self, classification: Classification, now: float
    ) -> _Concluded | None:
        if classification.quiet:
            self._onset.reset()
            self._rejected = None
            return None
        if self._rejected is _Rejected.MUSIC:
            return None
        if self._rejected is _Rejected.SIGNAL:
            if self._music.update(classification, now):
                return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_music")
            return None
        if self._onset.elapsed(now) >= self._config.min_needle_down_signal_s:
            return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_signal")
        return None

    def _step_needle_down(
        self, classification: Classification, now: float
    ) -> _Concluded | None:
        cfg = self._config
        if self._music.update(classification, now):
            return self._to(TurntableState.PLAYING, now, "sustained_music")
        if not classification.quiet:
            self._quiet.reset()
            if self._state_elapsed(now) >= cfg.max_needle_down_s:
                self._rejected = _Rejected.SIGNAL
                return self._to(TurntableState.IDLE, now, "no_music_in_time")
        elif self._quiet.elapsed(now) >= cfg.min_idle_silence_s:
            return self._to(TurntableState.IDLE, now, "quiet_after_onset")
        return None

    def _step_playing(
        self,
        classification: Classification,
        now: float,
        at_end_of_side: bool,
        near_track_end: bool,
    ) -> _Concluded | None:
        cfg = self._config
        if self._state_elapsed(now) >= cfg.max_playing_s:
            self._rejected = _Rejected.MUSIC
            return self._to(TurntableState.IDLE, now, "played_too_long")
        self._quiet_music.count(classification.musicish, now)
        if near_track_end and not at_end_of_side:
            self._end_gap.count(classification.music, now)
            self._end_quiet_music.count(classification.musicish, now)
            if (
                self._end_gap.full(now)
                and self._end_gap.fraction() <= _TRACK_END_MUSIC_MAX_FRACTION
                and self._end_quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(TurntableState.SILENCE, now, "near_track_end_density")
        else:
            self._end_gap.reset()
            self._end_quiet_music.reset()
        if classification.music:
            self._music.mark_music(now)
            self._quiet.reset()
            return None
        if at_end_of_side:
            # The musicish bound holds for the true-silence exit too: a long
            # decrescendo sits in the deadband, which the quiet timer counts,
            # and one dip below the floor would end the side mid-orchestra.
            quiet_elapsed = self._quiet.elapsed(now)
            if (
                quiet_elapsed >= cfg.min_run_out_silence_s
                and classification.above_floor
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(
                    TurntableState.RUN_OUT_GROOVE, now, "run_out_after_last_track"
                )
            if (
                quiet_elapsed >= cfg.min_idle_silence_s
                and not classification.above_floor
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(
                    TurntableState.STOPPED, now, "true_silence_after_last_track"
                )
            return None
        if not classification.quiet:
            if (
                self._music.music_absent_for(now) >= cfg.max_gap_silence_s
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(TurntableState.SILENCE, now, "no_music_in_deadband")
            self._quiet.reset()
            return None
        if self._quiet.elapsed(now) >= cfg.min_gap_silence_s:
            return self._to(TurntableState.SILENCE, now, "sustained_quiet")
        return None

    def _step_silence(
        self, classification: Classification, now: float, at_end_of_side: bool
    ) -> _Concluded | None:
        cfg = self._config
        if self._music.update(classification, now):
            return self._to(TurntableState.PLAYING, now, "music_resumed")
        if classification.music:
            # Loud blocks short of the music debounce count toward neither the
            # noisy fraction nor the timeout below.
            return None
        self._gap.count(classification.noisy, now)
        quiet_elapsed = self._state_elapsed(now)
        if quiet_elapsed < cfg.max_gap_silence_s:
            return None
        surface_noise = self._gap.fraction() >= _SURFACE_NOISE_MIN_FRACTION
        if (
            at_end_of_side
            and quiet_elapsed >= cfg.min_run_out_silence_s
            and surface_noise
        ):
            return self._to(TurntableState.RUN_OUT_GROOVE, now, "run_out_after_gap")
        if quiet_elapsed >= cfg.min_idle_silence_s:
            if not surface_noise:
                return self._to(TurntableState.STOPPED, now, "true_silence_after_gap")
            # Restarts the window, so a needle lifted after a noisy stretch is
            # still seen.
            self._gap.settled(now, cfg.min_idle_silence_s)
        return None

    def _step_run_out_groove(
        self, classification: Classification, now: float
    ) -> _Concluded | None:
        if self._music.update(classification, now):
            return self._to(TurntableState.PLAYING, now, "music_resumed")
        self._gap.count(classification.noisy, now)
        noisy = self._gap.settled(now, self._config.min_idle_silence_s)
        if noisy is not None and noisy <= _TRUE_SILENCE_MAX_FRACTION:
            return self._to(TurntableState.IDLE, now, "run_out_settled")
        return None

    def _step_stopped(
        self, classification: Classification, now: float
    ) -> _Concluded | None:
        cfg = self._config
        if not classification.quiet:
            if self._onset.elapsed(now) >= cfg.min_needle_down_signal_s:
                return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_signal")
            return None
        self._onset.reset()
        if self._state_elapsed(now) >= cfg.min_idle_silence_s:
            return self._to(TurntableState.IDLE, now, "quiet_after_stop")
        return None

    def _state_elapsed(self, now: float) -> float:
        if self._state_since is None:
            return 0.0
        return now - self._state_since

    def clip(self, seconds: float) -> Clip:
        return self._signal.clip(seconds)

    def flush(self) -> None:
        self._signal.flush()

    def start(self) -> None:
        self._signal.start()

    def stop(self) -> None:
        self._signal.stop()

    def _to(self, target: TurntableState, now: float, rule: str) -> _Concluded:
        # Built before the resets below, which discard the music onset.
        transition = TurntableTransition(
            prev=self.state,
            next=target,
            music_since=(
                self._music.onset_at if target is TurntableState.PLAYING else None
            ),
        )
        self.state = target
        self._state_since = now
        self._onset.reset()
        self._quiet.reset()
        self._music.reset()
        self._gap.restart(now)
        self._end_gap.reset()
        self._end_quiet_music.reset()
        self._quiet_music.reset()
        return _Concluded(transition, rule)
