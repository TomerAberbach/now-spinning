"""Layer 2: the playback state machine.

Reads the classified blocks layer 1 produces as states a turntable can be in,
returning at most one :class:`TurntableTransition` per step. Hysteresis (separate
silence and music thresholds) and per-condition debounce timers keep expected
silences (lead-in grooves, inter-track gaps, run-out) from firing spurious
transitions.

The machine drives its layer 1 rather than being handed classifications, because the
noise floor must learn only while nothing is playing and only this layer holds
the state that determines when that is (:data:`_FLOOR_LEARN_STATES`). How far
into a track and a side the needle has got cannot be determined here, so it
arrives as a :class:`SideExpectation` from the layer above.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from enum import Enum, StrEnum, auto

from .. import journal
from ..audio.clips import Clip
from ..config import TurntableConfig
from ..journal import entries
from .audio import AudioSignal, Classification


class TurntableState(StrEnum):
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
class TurntableTransition:
    """An accepted move between two states.

    It carries no moment of its own. Timing here is monotonic and arrives as
    a parameter, and the wall-clock instant a sink reports is stamped where
    sink vocabulary begins — so no layer reads a clock to make one of these.

    ``music_since`` is the exception that proves it: a moment on the time
    base rather than a clock reading. A transition into ``playing`` is
    reported a debounce after the music started, and everything that anchors
    a moment to music wants the start rather than the confirmation, so the
    transition carries where the machine measured it. None on every other
    transition.
    """

    prev: TurntableState
    next: TurntableState
    music_since: float | None = None


# The noise floor is what the system sounds like when nothing is playing, so it
# learns only in these states. Otherwise inter-track gaps would inflate it
# until they no longer read as above-floor. run_out_groove learns too: a lifted
# needle's residual noise must become the floor or run-out never settles to
# idle, and a stylus left looping merely inflates the floor toward the groove
# noise until the run-out reads as silence and settles, which is what an
# unattended side end should do.
_FLOOR_LEARN_STATES = {
    TurntableState.IDLE,
    TurntableState.STOPPED,
    TurntableState.RUN_OUT_GROOVE,
}

# Classify a gap by the density of noisy blocks over the whole quiet stretch,
# never by the lone block at a timeout: one click must not turn a stop into a
# run-out groove, nor keep a run-out from settling to idle.
_SURFACE_NOISE_MIN_FRACTION = 0.5  # ≥ this noisy → run-out groove
_TRUE_SILENCE_MAX_FRACTION = 0.2  # ≤ this noisy → genuinely silent

# Near the track's expected end, a collapse in music-block density is a gap
# even when groove noise stays loud and crackle pops above the music threshold;
# the strict mid-side rules can't see short, noisy gaps. Armed only near the
# expected end, and layer 3's gap holding catches a false fire, so
# this catches tight transitions at no cost to correctness.
_TRACK_END_GAP_WINDOW = 2.5  # judge music density over windows this long
# Real gaps measure ≤ ~0.04 music density; quiet endings still playing stay
# ≥ ~0.2. Sit near the gap side so soft ballad tails don't misread as gaps.
_TRACK_END_MUSIC_MAX_FRACTION = 0.08

# Separate quiet playing from gap/run-out groove noise by how often the level
# pokes above the groove-noise bound, not by any single block: quiet passages
# run ≥ ~0.25 of blocks above it, while real gaps and run-out grooves (with
# their click spikes and swish) stay ≤ ~0.15.
_QUIET_MUSIC_MAX_FRACTION = 0.2


class _Rejected(Enum):
    """Why the input was sent back to idle, and what it takes to believe again.

    Both are inputs that never stopped: the machine cannot wait them out, so it
    gives up and records what it gave up on. They differ in what would change
    its mind, which is the difference between the two timeouts.
    """

    # Sound that never became music. Real music is still a needle drop, so a
    # record put on over the hum plays one music debounce later than usual.
    SIGNAL = auto()
    # Music that outlasted any real side. It is a locked groove or a line input
    # left connected to something else, and more of it is not evidence: only
    # quiet clears this.
    MUSIC = auto()


class _DensityMeter:
    """Fraction of blocks matching a condition over the current window."""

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

    def window_elapsed(self, now: float) -> float:
        return 0.0 if self._window_start is None else now - self._window_start

    def fraction(self) -> float:
        return self._hits / self._blocks if self._blocks else 0.0


class _RollingDensity:
    """Hit fraction over the trailing window of time, judged every block.

    Unlike :class:`_DensityMeter`'s consecutive windows, this can't miss a
    short dip that straddles a window boundary.

    The window is half-open, ``(now - window_s, now]``, so it holds
    ``window_s`` divided by the block stride and no more. A closed one held a
    block longer: 2.5 s over 100 ms blocks kept 26 of them, and a gap the
    session judged at exactly the 0.2 bound replayed at 0.231 and went unseen.

    Ages are compared in whole milliseconds, because ``now`` accumulates a
    block at a time and the drift in the last bits is enough to decide
    whether the oldest block is inside a window it lands exactly on. Compared
    as floats the count moved between 25 and 26 within one side, so the same
    audio judged the same gap differently depending on how far into the
    record it fell.
    """

    def __init__(self, window_s: float):
        self._window_s = window_s
        self._entries: deque[tuple[float, bool]] = deque()

    def count(self, hit: bool, now: float) -> None:
        self._entries.append((now, hit))
        window_ms = round(self._window_s * 1000)
        while self._entries and round((now - self._entries[0][0]) * 1000) >= window_ms:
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

    A single loud block (needle-drop thump, crackle) must not read as
    playback. Dips below the music threshold within ``max_music_gap_s`` keep
    the clock running, since quiet music crosses the threshold only in sparse
    peaks; longer lapses or true silence restart it.
    """

    def __init__(self, config: TurntableConfig):
        self._config = config
        self._since: float | None = None  # onset start; None outside onsets
        # Last music block seen, tracked even outside onsets (when _since is
        # None).
        self._last_at: float | None = None

    def update(self, classification: Classification, now: float) -> bool:
        """Feed one classification; True once music has persisted for the debounce."""
        if classification.quiet:
            self.reset()
            return False
        stale = (
            self._last_at is not None
            and now - self._last_at > self._config.max_music_gap_s
        )
        if not classification.music:
            # Deadband (lead-in, surface noise): abandon a stale onset.
            if stale:
                self.reset()
            return False
        if self._since is None or stale:
            self._since = now
        self._last_at = now
        return now - self._since >= self._config.min_playing_music_s

    @property
    def onset_at(self) -> float | None:
        """When the run of music being timed began, if one is."""
        return self._since

    def mark_music(self, now: float) -> None:
        """Record a music block outside onset detection (while playing)."""
        self._last_at = now

    def music_absent_for(self, now: float) -> float:
        """Seconds since the last music block (0 when none seen yet)."""
        if self._last_at is None:
            return 0.0
        return now - self._last_at

    def reset(self) -> None:
        self._since = None
        self._last_at = None


class Turntable(ABC):
    """This layer, as the layer above drives it.

    ``step`` is what the album reads, and ``state`` is the machine's own
    conclusion, which a replay records. The rest is forwarded from the layer
    below: the clip identification is made from, and the lifecycle the stack
    is opened and closed by.
    """

    state: TurntableState

    @abstractmethod
    def step(
        self, now: float, *, expect: SideExpectation
    ) -> TurntableTransition | None:
        """Advance the machine by one block. Returns a transition or ``None``."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> Clip:
        """The last ``seconds`` of audio as a WAV, for identification."""
        ...

    @abstractmethod
    def flush(self) -> None:
        """Write out whatever the trace has accumulated."""
        ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...


class StateMachine(Turntable):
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
        self._state_since: float | None = None  # when the current state began
        self._onset = _Timer()  # sustained non-silence (needle-drop debounce)
        self._quiet = _Timer()  # sustained quiet (gap/stop/idle debounces)
        # Which rule concluded the last transition, for the journal.
        self._rule = ""
        self._music = _MusicClock(config)
        self._gap = _DensityMeter()  # noisy-block density of a quiet stretch
        # Music-block density near a track's end; rolling, so a short gap
        # can't hide across a window boundary.
        self._end_gap = _RollingDensity(_TRACK_END_GAP_WINDOW)
        # Musicish density over the same window as ``_end_gap``: the wider
        # ``_quiet_music`` window still holds the music before the collapse.
        self._end_quiet_music = _RollingDensity(_TRACK_END_GAP_WINDOW)
        # Musicish-block density while playing: tells quiet passages (which
        # keep poking above the groove-noise bound) from real gaps/run-out.
        self._quiet_music = _RollingDensity(config.max_gap_silence_s)
        # Set when a state times out on an input that never ends; cleared when
        # the input finally goes quiet.
        self._rejected: _Rejected | None = None

    def step(
        self, now: float, *, expect: SideExpectation
    ) -> TurntableTransition | None:
        """Advance the machine by one block. Returns a transition or ``None``.

        The block is measured and classified here rather than passed in, so
        that the floor learns against the state in force while the block was
        captured, the
        state this step may be about to leave.
        """
        if self._state_since is None:
            self._state_since = now

        classification = self._signal.observe(
            now, learning=self.state in _FLOOR_LEARN_STATES
        )
        transition = self._advance(classification, now, expect)
        if transition is not None:
            journal.write(
                entries.StateTransition(
                    prev=transition.prev.value,
                    next=transition.next.value,
                    level_dbfs=classification.level_dbfs,
                    floor=classification.floor_dbfs,
                    rule=self._rule,
                )
            )
        return transition

    def _advance(
        self, classification: Classification, now: float, expect: SideExpectation
    ) -> TurntableTransition | None:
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

    # -- per-state handling ---------------------------------------------------

    def _step_idle(
        self, classification: Classification, now: float
    ) -> TurntableTransition | None:
        if classification.quiet:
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
            if self._music.update(classification, now):
                return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_signal")
            return None
        # A signal onset after idle, debounced, is a needle drop.
        if self._onset.elapsed(now) >= self._config.min_needle_down_signal_s:
            return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_music")
        return None

    def _step_needle_down(
        self, classification: Classification, now: float
    ) -> TurntableTransition | None:
        cfg = self._config
        if self._music.update(classification, now):
            return self._to(TurntableState.PLAYING, now, "sustained_music")
        if not classification.quiet:
            self._quiet.reset()
            if self._state_elapsed(now) >= cfg.max_needle_down_s:
                # Sound that never became music and never went quiet either:
                # hum, a ground loop, a turntable left running. Quiet is
                # otherwise the only way out, so this holds needle_down for as
                # long as the noise lasts — which is to say forever.
                self._rejected = _Rejected.SIGNAL
                return self._to(TurntableState.IDLE, now, "quiet_after_onset")
        elif self._quiet.elapsed(now) >= cfg.min_idle_silence_s:
            # Onset was a false alarm; settle back to idle.
            return self._to(TurntableState.IDLE, now, "no_music_in_time")
        return None

    def _step_playing(
        self,
        classification: Classification,
        now: float,
        at_end_of_side: bool,
        near_track_end: bool,
    ) -> TurntableTransition | None:
        cfg = self._config
        if self._state_elapsed(now) >= cfg.max_playing_s:
            # Music running this long with no gap at all is not a side: it is a
            # locked groove, or a line input left connected to something that
            # is not the turntable. Every other exit from playing needs the
            # music to stop, and this one never does, so the state would be
            # held for as long as the source lasts — which is to say forever.
            self._rejected = _Rejected.MUSIC
            return self._to(TurntableState.IDLE, now, "played_too_long")
        self._quiet_music.count(classification.musicish, now)
        if near_track_end and not at_end_of_side:
            # The track should end soon: a window where music-block density
            # collapses is a gap, even one too short and noisy for the strict
            # rules below (tight transitions with loud groove noise/crackle).
            # A collapse that stays above the groove-noise bound is a quiet
            # passage, not a gap, so the same guard as the strict rules applies.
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
            # Music breaks any gap / run-out accounting.
            self._music.mark_music(now)
            self._quiet.reset()
            return None
        if at_end_of_side:
            # Last track of the side: once music stops we enter the run-out
            # groove (low-level surface noise above the floor) or true silence.
            # Both read as "not music", including deadband-level groove noise
            # that never crosses the silence threshold, so accumulate from the
            # first such classification and confirm here.
            #
            # Both are held to the musicish density too. A long decrescendo
            # sits in the deadband for its whole length, which the quiet timer
            # counts as if it were groove noise, and one dip below the floor
            # then ends the side while the orchestra is still playing.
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
        # Mid-side: a deadband-level quiet passage is still the track playing,
        # but only briefly. On records whose groove noise never reaches true
        # silence, a gap reads as a long music-free deadband stretch, so a
        # sustained absence of music blocks is also a gap.
        if not classification.quiet:
            if (
                self._music.music_absent_for(now) >= cfg.max_gap_silence_s
                and self._quiet_music.fraction() <= _QUIET_MUSIC_MAX_FRACTION
            ):
                return self._to(TurntableState.SILENCE, now, "no_music_in_deadband")
            self._quiet.reset()
            return None
        # Debounce so a momentary dip (a fade or drum break) doesn't trip a gap.
        if self._quiet.elapsed(now) >= cfg.min_gap_silence_s:
            return self._to(TurntableState.SILENCE, now, "sustained_quiet")
        return None

    def _step_silence(
        self, classification: Classification, now: float, at_end_of_side: bool
    ) -> TurntableTransition | None:
        cfg = self._config
        if self._music.update(classification, now):
            # Resume within the gap window: next track is playing.
            return self._to(TurntableState.PLAYING, now, "music_resumed")
        if classification.music:
            # Music onset still accumulating toward the debounce; the gap
            # timeout must not read these loud blocks as a gap.
            return None
        self._gap.count(classification.noisy, now)
        quiet_elapsed = self._state_elapsed(now)
        if quiet_elapsed < cfg.max_gap_silence_s:
            return None
        # Gap has outlasted a normal track gap. Run-out is plausible only at
        # the end of the side; a noisy gap mid-side (a quiet track tail, a long
        # band) stays a gap until music resumes or true silence confirms a stop.
        surface_noise = self._gap.fraction() >= _SURFACE_NOISE_MIN_FRACTION
        if (
            at_end_of_side
            and quiet_elapsed >= cfg.min_run_out_silence_s
            and surface_noise
        ):
            return self._to(TurntableState.RUN_OUT_GROOVE, now, "run_out_after_gap")
        if quiet_elapsed >= cfg.min_idle_silence_s:
            if not surface_noise:
                # True silence: the needle lifted or stopped.
                return self._to(TurntableState.STOPPED, now, "true_silence_after_gap")
            # Undecided: judge over rolling windows so a later change of
            # character (needle lifted after a noisy stretch) is still seen.
            if self._gap.window_elapsed(now) >= cfg.min_idle_silence_s:
                self._gap.restart(now)
        return None

    def _step_run_out_groove(
        self, classification: Classification, now: float
    ) -> TurntableTransition | None:
        if self._music.update(classification, now):
            # Unexpected music (e.g. a flipped side): re-evaluate.
            return self._to(TurntableState.PLAYING, now, "music_resumed")
        # Judge windows of min_idle_silence_s: a mostly-silent window means
        # the needle was lifted; a noisy one (surface noise still looping)
        # starts a fresh window rather than waiting forever.
        self._gap.count(classification.noisy, now)
        if self._gap.window_elapsed(now) < self._config.min_idle_silence_s:
            return None
        if self._gap.fraction() <= _TRUE_SILENCE_MAX_FRACTION:
            return self._to(TurntableState.IDLE, now, "run_out_settled")
        self._gap.restart(now)
        return None

    def _step_stopped(
        self, classification: Classification, now: float
    ) -> TurntableTransition | None:
        cfg = self._config
        if not classification.quiet:
            # Renewed signal (music included): treat as a fresh needle drop;
            # needle_down then confirms sustained music before playing.
            if self._onset.elapsed(now) >= cfg.min_needle_down_signal_s:
                return self._to(TurntableState.NEEDLE_DOWN, now, "sustained_signal")
            return None
        self._onset.reset()
        if self._state_elapsed(now) >= cfg.min_idle_silence_s:
            return self._to(TurntableState.IDLE, now, "quiet_after_stop")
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

    def clip(self, seconds: float) -> Clip:
        return self._signal.clip(seconds)

    def flush(self) -> None:
        self._signal.flush()

    def start(self) -> None:
        self._signal.start()

    def stop(self) -> None:
        self._signal.stop()

    # -- driving --------------------------------------------------------------

    def _to(self, target: TurntableState, now: float, rule: str) -> TurntableTransition:
        """Move to ``target``, recording which rule concluded it.

        Several rules reach the same state — three of them find a gap, and a
        side ends by two — so the pair of states alone cannot say what the
        machine concluded from. ``rule`` is what the journal carries.
        """
        self._rule = rule
        # Read before the clocks are reset below: the run of music that
        # confirmed a playing state began min_playing_music_s before this
        # moment, and nothing else records where.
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
        return transition
