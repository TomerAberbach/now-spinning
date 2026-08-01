"""Layer 2: the playback state machine.

Reads the classified frames layer 1 produces as states a turntable can be in,
returning at most one :class:`Transition` per step. Hysteresis (separate
silence and music thresholds) and per-condition debounce timers keep expected
silences (lead-in grooves, inter-track gaps, run-out) from firing spurious
transitions.

The machine drives its layer 1 rather than being handed frames, because the
noise floor must learn only while nothing is playing and only this layer holds
the state that determines when that is (:data:`_FLOOR_LEARN_STATES`). How far
into a track and a side the needle has got cannot be determined here, so it
arrives as a :class:`SideExpectation` from the layer above.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum, StrEnum, auto
from typing import Protocol

from .. import journal
from ..config import StateConfig
from ..journal import records
from .audio import Frame


class State(StrEnum):
    """Playback states the turntable can be in.

    A ``StrEnum`` serializes to JSON and both compares against and emits the
    plain lowercase name used in webhook payloads.
    """

    IDLE = "idle"
    NEEDLE_DOWN = "needle_down"
    PLAYING = "playing"
    # Quiet during playback: between tracks, or after the side's last track.
    SILENCE = "silence"
    RUN_OUT_GROOVE = "run_out_groove"
    STOPPED = "stopped"


@dataclass(frozen=True)
class Transition:
    """An accepted move between two states.

    It carries no moment of its own. Timing here is monotonic and arrives as
    a parameter, and the wall-clock instant a sink reports is stamped where
    sink vocabulary begins — so no layer reads a clock to make one of these.
    """

    prev: State
    next: State


# The noise floor is what the system sounds like when nothing is playing, so it
# learns only in these states. Otherwise inter-track gaps would inflate it
# until they no longer read as above-floor. run_out_groove learns too: a lifted
# needle's residual noise must become the floor or run-out never settles to
# idle, and a stylus left looping merely inflates the floor toward the groove
# noise until the run-out reads as silence and settles, which is what an
# unattended side end should do.
_FLOOR_LEARN_STATES = {State.IDLE, State.STOPPED, State.RUN_OUT_GROOVE}

# Classify a gap by the density of noisy frames over the whole quiet stretch,
# never by the lone frame at a timeout: one click must not turn a stop into a
# run-out groove, nor keep a run-out from settling to idle.
_SURFACE_NOISE_MIN_FRACTION = 0.5  # ≥ this noisy → run-out groove
_TRUE_SILENCE_MAX_FRACTION = 0.2  # ≤ this noisy → genuinely silent

# Near the track's expected end, a collapse in music-frame density is a gap
# even when groove noise stays loud and crackle pops above the music threshold;
# the strict mid-side rules can't see short, noisy gaps. Armed only near the
# expected end, and layer 3's gap holding catches a false fire, so
# this catches tight transitions at no cost to correctness.
_TRACK_END_GAP_WINDOW = 2.5  # judge music density over windows this long
# Real gaps measure ≤ ~0.04 music density; quiet endings still playing stay
# ≥ ~0.2. Sit near the gap side so soft ballad tails don't misread as gaps.
_TRACK_END_MUSIC_MAX_FRACTION = 0.08

# Separate quiet playing from gap/run-out groove noise by how often the level
# pokes above the groove-noise bound, not by any single frame: quiet passages
# run ≥ ~0.25 of frames above it, while real gaps and run-out grooves (with
# their click spikes and swish) stay ≤ ~0.15.
_QUIET_MUSIC_MAX_FRACTION = 0.2


class _Rejected(Enum):
    """Why the input was sent back to idle, and what it takes to believe again.

    Both are inputs that never stopped: the machine cannot wait them out, so it
    gives up and records what it gave up on. They differ in what would change
    its mind, which is the difference between the two timeouts.
    """

    # Signal that never became music. Real music is still a needle drop, so a
    # record put on over the hum plays one music debounce later than usual.
    SIGNAL = auto()
    # Music that outlasted any real side. It is a locked groove or a line input
    # left connected to something else, and more of it is not evidence: only
    # quiet clears this.
    MUSIC = auto()


class Signal(Protocol):
    """The layer-1 interface this machine drives.

    ``observe`` is what the machine itself reads. The rest is forwarded
    through :class:`StateMachine` unchanged: the clip the layer above
    identifies from, and the lifecycle it opens and closes the stack by.
    """

    def observe(self, now: float, *, learning: bool) -> Frame: ...

    def clip(self, seconds: float) -> bytes: ...

    def flush(self) -> None: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


class DensityMeter:
    """Fraction of frames matching a condition over the current window."""

    def __init__(self):
        self.restart(None)

    def restart(self, now: float | None) -> None:
        self._frames = 0
        self._hits = 0
        self._window_start = now

    def count(self, hit: bool, now: float) -> None:
        if self._window_start is None:
            self._window_start = now
        self._frames += 1
        if hit:
            self._hits += 1

    def window_elapsed(self, now: float) -> float:
        return 0.0 if self._window_start is None else now - self._window_start

    def fraction(self) -> float:
        return self._hits / self._frames if self._frames else 0.0


class RollingDensity:
    """Hit fraction over the trailing window of time, judged every frame.

    Unlike :class:`DensityMeter`'s consecutive windows, this can't miss a
    short dip that straddles a window boundary.
    """

    def __init__(self, window_s: float):
        self._window_s = window_s
        self._entries: deque[tuple[float, bool]] = deque()

    def count(self, hit: bool, now: float) -> None:
        self._entries.append((now, hit))
        cutoff = now - self._window_s
        while self._entries and self._entries[0][0] < cutoff:
            self._entries.popleft()

    def full(self, now: float) -> bool:
        """True once the trailing window is fully populated."""
        return bool(self._entries) and self._entries[0][0] <= now - self._window_s * 0.9

    def fraction(self) -> float:
        if not self._entries:
            return 0.0
        return sum(hit for _, hit in self._entries) / len(self._entries)

    def reset(self) -> None:
        self._entries.clear()


@dataclass(frozen=True)
class SideExpectation:
    """Where the layer above expects the needle to be.

    Neither can be derived from the signal: distinguishing a run-out groove
    from an inter-track gap takes the tracklist, and so does determining that
    a track is due to end. The machine takes them as input rather than
    reaching for them.
    """

    at_end_of_side: bool = False
    near_track_end: bool = False


class _Timer:
    """Time elapsed since a condition started holding; off until started."""

    def __init__(self):
        self._since: float | None = None

    def elapsed(self, now: float) -> float:
        """Elapsed time since the condition started, starting it if needed."""
        if self._since is None:
            self._since = now
        return now - self._since

    def reset(self) -> None:
        self._since = None


class _MusicClock:
    """Sustained-music detection.

    A single loud frame (needle-drop thump, crackle) must not read as
    playback. Dips below the music threshold within ``music_gap_grace_s`` keep
    the clock running, since quiet music crosses the threshold only in sparse
    peaks; longer lapses or true silence restart it.
    """

    def __init__(self, config: StateConfig):
        self._config = config
        self._since: float | None = None  # onset start; None outside onsets
        # Last music frame seen, tracked even outside onsets (when _since is
        # None).
        self._last_at: float | None = None

    def update(self, frame: Frame, now: float) -> bool:
        """Feed one frame; True once music has persisted for the debounce."""
        if frame.quiet:
            self.reset()
            return False
        stale = (
            self._last_at is not None
            and now - self._last_at > self._config.music_gap_grace_s
        )
        if not frame.music:
            # Deadband (lead-in, surface noise): abandon a stale onset.
            if stale:
                self.reset()
            return False
        if self._since is None or stale:
            self._since = now
        self._last_at = now
        return now - self._since >= self._config.music_debounce_s

    def mark_music(self, now: float) -> None:
        """Record a music frame outside onset detection (while playing)."""
        self._last_at = now

    def music_absent_for(self, now: float) -> float:
        """Seconds since the last music frame (0 when none seen yet)."""
        if self._last_at is None:
            return 0.0
        return now - self._last_at

    def reset(self) -> None:
        self._since = None
        self._last_at = None


class StateMachine:
    def __init__(
        self, config: StateConfig, signal: Signal, *, initial: State = State.IDLE
    ):
        self._config = config
        self._signal = signal
        self.state = initial
        self._state_since: float | None = None  # when the current state began
        self._onset = _Timer()  # sustained non-silence (needle-drop debounce)
        self._quiet = _Timer()  # sustained quiet (gap/stop/idle debounces)
        self._music = _MusicClock(config)
        self._gap = DensityMeter()  # noisy-frame density of a quiet stretch
        # Music-frame density near a track's end; rolling, so a short gap
        # can't hide across a window boundary.
        self._end_gap = RollingDensity(_TRACK_END_GAP_WINDOW)
        # Musicish density over the same window as ``_end_gap``: the wider
        # ``_quiet_music`` window still holds the music before the collapse.
        self._end_quiet_music = RollingDensity(_TRACK_END_GAP_WINDOW)
        # Musicish-frame density while playing: tells quiet passages (which
        # keep poking above the groove-noise bound) from real gaps/run-out.
        self._quiet_music = RollingDensity(config.gap_max_silence_s)
        # Set when a state times out on an input that never ends; cleared when
        # the input finally goes quiet.
        self._rejected: _Rejected | None = None

    def step(
        self, now: float, *, expect: SideExpectation | None = None
    ) -> Transition | None:
        """Advance the machine by one frame. Returns a transition or ``None``.

        The frame is measured here rather than passed in, so that the floor
        learns against the state in force while the block was captured, the
        state this step may be about to leave.
        """
        if self._state_since is None:
            self._state_since = now
        if expect is None:
            expect = SideExpectation()

        frame = self._signal.observe(now, learning=self.state in _FLOOR_LEARN_STATES)
        transition = self._advance(frame, now, expect)
        if transition is not None:
            journal.write(
                records.StateTransition(
                    prev=transition.prev.value,
                    next=transition.next.value,
                    level_dbfs=frame.level_dbfs,
                    floor=frame.floor_dbfs,
                )
            )
        return transition

    def _advance(
        self, frame: Frame, now: float, expect: SideExpectation
    ) -> Transition | None:
        if self.state is State.IDLE:
            return self._step_idle(frame, now)
        if self.state is State.NEEDLE_DOWN:
            return self._step_needle_down(frame, now)
        if self.state is State.PLAYING:
            return self._step_playing(
                frame, now, expect.at_end_of_side, expect.near_track_end
            )
        if self.state is State.SILENCE:
            return self._step_silence(frame, now, expect.at_end_of_side)
        if self.state is State.RUN_OUT_GROOVE:
            return self._step_run_out_groove(frame, now)
        if self.state is State.STOPPED:
            return self._step_stopped(frame, now)
        return None

    # -- per-state handling ---------------------------------------------------

    def _step_idle(self, frame: Frame, now: float) -> Transition | None:
        if frame.quiet:
            # The input fell quiet, so whatever the machine gave up on is gone
            # and the next onset is worth believing again.
            self._onset.reset()
            self._rejected = None
            return None
        if self._rejected is _Rejected.MUSIC:
            # Music already ran past the length of any side without a single
            # gap. More of it says the same thing, so nothing but quiet gets
            # out of idle.
            return None
        if self._rejected is _Rejected.SIGNAL:
            # This signal already sat out a whole needle_down without becoming
            # music, so it is the system humming, not a needle in a groove.
            # Only real music gets out of idle until the input goes quiet.
            if self._music.update(frame, now):
                return self._to(State.NEEDLE_DOWN, now)
            return None
        # Signal onset after idle, debounced, is a needle drop.
        if self._onset.elapsed(now) >= self._config.needle_drop_debounce_s:
            return self._to(State.NEEDLE_DOWN, now)
        return None

    def _step_needle_down(self, frame: Frame, now: float) -> Transition | None:
        cfg = self._config
        if self._music.update(frame, now):
            return self._to(State.PLAYING, now)
        if not frame.quiet:
            self._quiet.reset()
            if self._state_elapsed(now) >= cfg.needle_down_timeout_s:
                # Signal that never became music and never went quiet either:
                # hum, a ground loop, a turntable left running. Quiet is
                # otherwise the only way out, so this holds needle_down for as
                # long as the noise lasts — which is to say forever.
                self._rejected = _Rejected.SIGNAL
                return self._to(State.IDLE, now)
        elif self._quiet.elapsed(now) >= cfg.idle_confirm_silence_s:
            # Onset was a false alarm; settle back to idle.
            return self._to(State.IDLE, now)
        return None

    def _step_playing(
        self, frame: Frame, now: float, at_end_of_side: bool, near_track_end: bool
    ) -> Transition | None:
        cfg = self._config
        if self._state_elapsed(now) >= cfg.playing_timeout_s:
            # Music running this long with no gap at all is not a side: it is a
            # locked groove, or a line input left connected to something that
            # is not the turntable. Every other exit from playing needs the
            # music to stop, and this one never does, so the state would be
            # held for as long as the source lasts — which is to say forever.
            self._rejected = _Rejected.MUSIC
            return self._to(State.IDLE, now)
        self._quiet_music.count(frame.musicish, now)
        if near_track_end and not at_end_of_side:
            # The track should end soon: a window where music-frame density
            # collapses is a gap, even one too short and noisy for the strict
            # rules below (tight transitions with loud groove noise/crackle).
            # A collapse that stays above the groove-noise bound is a quiet
            # passage, not a gap, so the same guard as the strict rules applies.
            self._end_gap.count(frame.music, now)
            self._end_quiet_music.count(frame.musicish, now)
            if (
                self._end_gap.full(now)
                and self._end_gap.fraction() <= _TRACK_END_MUSIC_MAX_FRACTION
                and self._end_quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(State.SILENCE, now)
        else:
            self._end_gap.reset()
            self._end_quiet_music.reset()
        if frame.music:
            # Music breaks any gap / run-out accounting.
            self._music.mark_music(now)
            self._quiet.reset()
            return None
        if at_end_of_side:
            # Last track of the side: once music stops we enter the run-out
            # groove (low-level surface noise above the floor) or true silence.
            # Both read as "not music", including deadband-level groove noise
            # that never crosses the silence threshold, so accumulate from the
            # first such frame and confirm here.
            quiet_elapsed = self._quiet.elapsed(now)
            if (
                quiet_elapsed >= cfg.run_out_min_silence_s
                and frame.above_floor
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(State.RUN_OUT_GROOVE, now)
            if quiet_elapsed >= cfg.idle_confirm_silence_s and not frame.above_floor:
                return self._to(State.STOPPED, now)
            return None
        # Mid-side: a deadband-level quiet passage is still the track playing,
        # but only briefly. On records whose groove noise never reaches true
        # silence, a gap reads as a long music-free deadband stretch, so a
        # sustained absence of music frames is also a gap.
        if not frame.quiet:
            if (
                self._music.music_absent_for(now) >= cfg.gap_max_silence_s
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(State.SILENCE, now)
            self._quiet.reset()
            return None
        # Debounce so a momentary dip (a fade or drum break) doesn't trip a gap.
        if self._quiet.elapsed(now) >= cfg.silence_debounce_s:
            return self._to(State.SILENCE, now)
        return None

    def _step_silence(
        self, frame: Frame, now: float, at_end_of_side: bool
    ) -> Transition | None:
        cfg = self._config
        if self._music.update(frame, now):
            # Resume within the gap window: next track is playing.
            return self._to(State.PLAYING, now)
        if frame.music:
            # Music onset still accumulating toward the debounce; the gap
            # timeout must not read these loud frames as a gap.
            return None
        self._gap.count(frame.noisy, now)
        quiet_elapsed = self._state_elapsed(now)
        if quiet_elapsed < cfg.gap_max_silence_s:
            return None
        # Gap has outlasted a normal track gap. Run-out is plausible only at
        # the end of the side; a noisy gap mid-side (a quiet track tail, a long
        # band) stays a gap until music resumes or true silence confirms a stop.
        surface_noise = self._gap.fraction() >= _SURFACE_NOISE_MIN_FRACTION
        if (
            at_end_of_side
            and quiet_elapsed >= cfg.run_out_min_silence_s
            and surface_noise
        ):
            return self._to(State.RUN_OUT_GROOVE, now)
        if quiet_elapsed >= cfg.idle_confirm_silence_s:
            if not surface_noise:
                # True silence: the needle lifted or stopped.
                return self._to(State.STOPPED, now)
            # Undecided: judge over rolling windows so a later change of
            # character (needle lifted after a noisy stretch) is still seen.
            if self._gap.window_elapsed(now) >= cfg.idle_confirm_silence_s:
                self._gap.restart(now)
        return None

    def _step_run_out_groove(self, frame: Frame, now: float) -> Transition | None:
        if self._music.update(frame, now):
            # Unexpected music (e.g. a flipped side): re-evaluate.
            return self._to(State.PLAYING, now)
        # Judge windows of idle_confirm_silence_s: a mostly-silent window means
        # the needle was lifted; a noisy one (surface noise still looping)
        # starts a fresh window rather than waiting forever.
        self._gap.count(frame.noisy, now)
        if self._gap.window_elapsed(now) < self._config.idle_confirm_silence_s:
            return None
        if self._gap.fraction() <= _TRUE_SILENCE_MAX_FRACTION:
            return self._to(State.IDLE, now)
        self._gap.restart(now)
        return None

    def _step_stopped(self, frame: Frame, now: float) -> Transition | None:
        cfg = self._config
        if not frame.quiet:
            # Renewed signal (music included): treat as a fresh needle drop;
            # needle_down then confirms sustained music before playing.
            if self._onset.elapsed(now) >= cfg.needle_drop_debounce_s:
                return self._to(State.NEEDLE_DOWN, now)
            return None
        self._onset.reset()
        if self._state_elapsed(now) >= cfg.idle_confirm_silence_s:
            return self._to(State.IDLE, now)
        return None

    def _state_elapsed(self, now: float) -> float:
        """How long the machine has held the current state."""
        if self._state_since is None:
            return 0.0
        return now - self._state_since

    # -- forwarded to the signal ----------------------------------------------
    #
    # The layer above needs audio to identify what is playing, and the source's
    # health to run its loop. Both are layer 1's, and passing them through
    # keeps the layering adjacent rather than handing out the signal itself.
    # Only ``clip`` passes data, and adding a second of those is a design
    # decision, not a patch.

    def clip(self, seconds: float) -> bytes:
        return self._signal.clip(seconds)

    def flush(self) -> None:
        self._signal.flush()

    def start(self) -> None:
        self._signal.start()

    def stop(self) -> None:
        self._signal.stop()

    # -- driving --------------------------------------------------------------

    def _to(self, target: State, now: float) -> Transition:
        transition = Transition(prev=self.state, next=target)
        self.state = target
        self._state_since = now
        self._onset.reset()
        self._quiet.reset()
        self._music.reset()
        self._gap.restart(now)
        self._end_gap.reset()
        self._end_quiet_music.reset()
        self._quiet_music.reset()
        return transition
