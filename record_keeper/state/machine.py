"""The playback state machine: granular transitions from level + timing.

Every accepted transition is returned to the caller as a :class:`Transition`.
The machine is deliberately pure: it takes a measured level, the current noise
floor, and a monotonic timestamp, and returns at most one transition per step.
Hysteresis (separate silence/music thresholds) and per-condition debounce
timers keep expected silences (lead-in grooves, inter-track gaps, run-out) from
producing spurious transitions.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import StateConfig
from ..models import State, Transition


@dataclass(frozen=True)
class _Frame:
    """One analysed frame, classified against the thresholds and noise floor."""

    music: bool  # loud enough to call music
    quiet: bool  # quiet enough to call silence
    above_floor: bool  # quiet but carrying surface noise above the floor


class StateMachine:
    def __init__(self, config: StateConfig, *, initial: State = State.IDLE):
        self._config = config
        self.state = initial
        self._state_since: float | None = None  # when the current state began
        # Generic condition timers, reset as conditions change.
        self._signal_since: float | None = None  # sustained non-silence
        self._silence_since: float | None = None  # sustained true silence

    def step(
        self,
        level_dbfs: float,
        floor_dbfs: float,
        now: float,
        *,
        at_end_of_side: bool = False,
    ) -> Transition | None:
        """Advance the machine by one frame. Returns a transition or ``None``."""
        if self._state_since is None:
            self._state_since = now

        frame = self._classify(level_dbfs, floor_dbfs)
        if self.state is State.IDLE:
            return self._step_idle(frame, now)
        if self.state is State.NEEDLE_DOWN:
            return self._step_needle_down(frame, now)
        if self.state is State.PLAYING:
            return self._step_playing(frame, now, at_end_of_side)
        if self.state is State.INTER_TRACK_SILENCE:
            return self._step_inter_track_silence(frame, now, at_end_of_side)
        if self.state is State.RUN_OUT_GROOVE:
            return self._step_run_out_groove(frame, now)
        if self.state is State.STOPPED:
            return self._step_stopped(frame, now)
        return None

    # -- per-state handling ---------------------------------------------------

    def _step_idle(self, frame: _Frame, now: float) -> Transition | None:
        # Signal onset after idle, debounced, is a needle drop.
        if not frame.quiet:
            self._signal_since = self._signal_since or now
            if now - self._signal_since >= self._config.needle_drop_debounce:
                return self._to(State.NEEDLE_DOWN, now)
        else:
            self._signal_since = None
        return None

    def _step_needle_down(self, frame: _Frame, now: float) -> Transition | None:
        cfg = self._config
        if frame.music:
            return self._to(State.PLAYING, now)
        if frame.quiet:
            self._silence_since = self._silence_since or now
            if now - self._silence_since >= cfg.idle_confirm_silence:
                # Onset was a false alarm; settle back to idle.
                return self._to(State.IDLE, now)
        else:
            self._silence_since = None
        return None

    def _step_playing(
        self, frame: _Frame, now: float, at_end_of_side: bool
    ) -> Transition | None:
        cfg = self._config
        if frame.music:
            # Music breaks any inter-track / run-out accounting.
            self._silence_since = None
            return None
        if at_end_of_side:
            # Last track of the side: once the music stops we are into the
            # run-out groove (low-level surface noise above the floor) or true
            # silence. Both read as "not music" — including deadband-level
            # groove noise that never crosses the silence threshold — so we
            # accumulate from the first such frame and confirm here.
            self._silence_since = self._silence_since or now
            quiet_elapsed = now - self._silence_since
            if quiet_elapsed >= cfg.run_out_min_silence and frame.above_floor:
                return self._to(State.RUN_OUT_GROOVE, now)
            if quiet_elapsed >= cfg.idle_confirm_silence and not frame.above_floor:
                return self._to(State.STOPPED, now)
            return None
        # Mid-side: a deadband-level quiet passage is still the track playing;
        # only true silence (below the silence threshold) is an inter-track gap.
        if not frame.quiet:
            self._silence_since = None
            return None
        # Debounce so a momentary dip (a fade or drum break) doesn't trip a gap.
        self._silence_since = self._silence_since or now
        if now - self._silence_since >= cfg.silence_debounce:
            return self._to(State.INTER_TRACK_SILENCE, now)
        return None

    def _step_inter_track_silence(
        self, frame: _Frame, now: float, at_end_of_side: bool
    ) -> Transition | None:
        cfg = self._config
        if frame.music:
            # Resume within the gap window: next track is playing.
            return self._to(State.PLAYING, now)
        quiet_elapsed = now - (self._state_since or now)
        if quiet_elapsed < cfg.inter_track_max_silence:
            return None
        # Gap has outlasted a normal inter-track silence.
        if frame.above_floor or at_end_of_side:
            if quiet_elapsed >= cfg.run_out_min_silence:
                return self._to(State.RUN_OUT_GROOVE, now)
        elif quiet_elapsed >= cfg.idle_confirm_silence:
            # True silence mid-side: the needle was lifted / stopped.
            return self._to(State.STOPPED, now)
        return None

    def _step_run_out_groove(self, frame: _Frame, now: float) -> Transition | None:
        if frame.music:
            # Unexpected music (e.g. a flipped side): re-evaluate.
            return self._to(State.PLAYING, now)
        if frame.above_floor:
            self._silence_since = None
        else:
            self._silence_since = self._silence_since or now
            if now - self._silence_since >= self._config.idle_confirm_silence:
                return self._to(State.IDLE, now)
        return None

    def _step_stopped(self, frame: _Frame, now: float) -> Transition | None:
        cfg = self._config
        if frame.music:
            return self._to(State.PLAYING, now)
        if not frame.quiet:
            # Renewed signal but not yet music: treat as a fresh needle drop.
            self._signal_since = self._signal_since or now
            if now - self._signal_since >= cfg.needle_drop_debounce:
                return self._to(State.NEEDLE_DOWN, now)
            return None
        self._signal_since = None
        if now - (self._state_since or now) >= cfg.idle_confirm_silence:
            return self._to(State.IDLE, now)
        return None

    # -- driving --------------------------------------------------------------

    def _to(self, target: State, now: float) -> Transition:
        # ``now`` is a monotonic clock for timing; the transition is
        # stamped wall-clock for the webhook ``occurred_at``.
        transition = Transition.now(self.state, target)
        self.state = target
        self._state_since = now
        self._signal_since = None
        self._silence_since = None
        return transition

    # -- frame classification -------------------------------------------------

    def _classify(self, level_dbfs: float, floor_dbfs: float) -> _Frame:
        return _Frame(
            music=self._is_music(level_dbfs),
            quiet=self._is_quiet(level_dbfs),
            above_floor=self._above_floor(level_dbfs, floor_dbfs),
        )

    def _is_music(self, level_dbfs: float) -> bool:
        return level_dbfs >= self._config.music_threshold_dbfs

    def _is_quiet(self, level_dbfs: float) -> bool:
        return level_dbfs <= self._config.silence_threshold_dbfs

    def _above_floor(self, level_dbfs: float, floor_dbfs: float) -> bool:
        """True when quiet audio still carries surface noise above the floor."""
        return level_dbfs > floor_dbfs + self._config.noise_floor_margin_db
