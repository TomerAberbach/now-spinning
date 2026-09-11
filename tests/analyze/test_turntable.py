from collections.abc import Sequence

import pytest

from now_spinning.analyze.audio import AudioSignal, Classification, classify
from now_spinning.analyze.turntable import (
    SideExpectation,
    StateMachine,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio.clips import Clip
from now_spinning.config import TurntableConfig
from tests.fakes import clip_of

# Fixed floor for deterministic classification. Levels are in-band (see
# audio/levels.py), so these sit well below broadband readings. With the
# defaults: silence_threshold = -72, music_threshold = -44, groove-noise
# bound = -66, floor margin = 6. So at floor = -95: "above floor" means
# level > -89.
FLOOR = -95.0
DT = 0.1  # 100 ms analysis frames

MUSIC = -30.0  # >= music threshold
QUIET_MUSIC = -55.0  # deadband, but above the groove-noise bound: quiet playing
LEAD_IN = -68.0  # not silent, not music: a needle-drop / lead-in groove
SURFACE = -80.0  # quiet, but above the floor → surface noise / run-out
SILENCE = -110.0  # true silence, at/below the floor


class _ScriptedSignal(AudioSignal):
    """Layer 1, scripted: classifies whatever level the driver last set.

    Standing in for the real one keeps these tests about transition rules
    rather than about measuring audio, and lets a case hold the floor at a
    fixed value (or at ``None``, for a floor never learned).
    """

    def __init__(self, config: TurntableConfig):
        self._config = config
        self.level = SILENCE
        self.floor: float | None = FLOOR
        # Frames the machine allowed the floor to learn from, which is a rule
        # of its own (see ``_FLOOR_LEARN_STATES``).
        self.learned = 0

    def observe(self, now: float, *, learning: bool) -> Classification:
        if learning:
            self.learned += 1
        return classify(self.level, self.floor, self._config)

    # The rest of layer 1's surface, which the machine only forwards.
    def clip(self, seconds: float) -> Clip:
        return clip_of()

    def flush(self) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class Turntable:
    """A real state machine over a scripted layer 1."""

    def __init__(
        self,
        config: TurntableConfig | None = None,
        *,
        initial: TurntableState = TurntableState.IDLE,
    ):
        config = config or TurntableConfig()
        self.signal = _ScriptedSignal(config)
        self.machine = StateMachine(config, self.signal, initial=initial)

    @property
    def state(self) -> TurntableState:
        return self.machine.state

    def step(
        self,
        level: float,
        floor: float | None,
        now: float,
        *,
        at_end_of_side: bool = False,
        near_track_end: bool = False,
    ) -> TurntableTransition | None:
        self.signal.level = level
        self.signal.floor = floor
        return self.machine.step(
            now,
            expect=SideExpectation(
                at_end_of_side=at_end_of_side, near_track_end=near_track_end
            ),
        )


def drive(
    machine: Turntable,
    segments: Sequence[tuple[float, float, bool]],
    floor: float | None = FLOOR,
) -> list[TurntableState]:
    """Feed (level, seconds, at_end_of_side) segments; collect transitions.

    Returns the target states the machine entered, in order.
    """
    transitions: list[TurntableState] = []
    t = 0.0
    for level, seconds, at_end in segments:
        steps = max(1, round(seconds / DT))
        for _ in range(steps):
            transition = machine.step(level, floor, t, at_end_of_side=at_end)
            if transition is not None:
                transitions.append(transition.next)
            t += DT
    return transitions


def test_full_session_transition_order() -> None:
    machine = Turntable(TurntableConfig())
    order = drive(
        machine,
        [
            (SILENCE, 1.0, False),  # idle, no spurious transition
            (LEAD_IN, 0.8, False),  # needle drop (after 0.5s debounce)
            (MUSIC, 2.0, False),  # track 1 playing (after 1.5s music debounce)
            (SURFACE, 2.0, False),  # inter-track gap (< 4s), expect resume
            (MUSIC, 2.0, False),  # track 2 playing
            (SURFACE, 7.0, True),  # last track: run-out groove (> 6s, surface)
            (SILENCE, 9.0, True),  # surface noise gone → idle (> 8s)
        ],
    )
    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
        TurntableState.RUN_OUT_GROOVE,
        TurntableState.IDLE,
    ]


def test_expected_silences_do_not_transition() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A 3-second inter-track gap (< max_gap_silence_s=4) then resume must
    # produce exactly one gap and one resume, no spurious run-out/stopped.
    order = drive(
        machine,
        [
            (MUSIC, 0.5, False),
            (SURFACE, 3.0, False),
            (MUSIC, 2.0, False),
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_needle_drop_debounce_rejects_brief_blip() -> None:
    machine = Turntable(TurntableConfig())
    # A blip shorter than min_needle_down_signal_s (0.5s) must not leave idle.
    order = drive(
        machine,
        [
            (SILENCE, 0.5, False),
            (LEAD_IN, 0.2, False),  # too brief
            (SILENCE, 1.0, False),
        ],
    )
    assert order == []
    assert machine.state is TurntableState.IDLE


def test_needle_thump_does_not_start_playing() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.NEEDLE_DOWN)
    # A needle-drop thump (one music-level classification) amid lead-in groove noise
    # must not read as playback; sustained music must.
    order = drive(
        machine,
        [
            (MUSIC, 0.1, False),  # the thump
            (LEAD_IN, 3.0, False),  # lead-in groove, longer than max_music_gap_s
            (MUSIC, 2.0, False),  # actual music
        ],
    )
    assert order == [TurntableState.PLAYING]
    assert machine.state is TurntableState.PLAYING


def test_music_dip_within_grace_keeps_accumulating() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.NEEDLE_DOWN)
    # A short dip into the deadband (a fade, a quiet passage) must not restart
    # the music debounce clock.
    order = drive(
        machine,
        [
            (MUSIC, 1.0, False),
            (LEAD_IN, 0.3, False),  # dip shorter than the grace window
            (MUSIC, 1.0, False),
        ],
    )
    assert order == [TurntableState.PLAYING]


def test_noisy_gap_that_never_reaches_silence_is_still_a_gap() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # Some records' inter-track groove noise stays in the deadband (never
    # "quiet"). A sustained music-free stretch must still register as a gap,
    # and the next track as a resume.
    order = drive(
        machine,
        [
            (MUSIC, 2.0, False),
            (LEAD_IN, 4.5, False),  # gap: deadband-level surface noise
            (MUSIC, 2.0, False),
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_brief_deadband_dip_is_not_a_gap() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A quiet passage shorter than max_gap_silence_s stays "playing".
    order = drive(
        machine,
        [
            (MUSIC, 2.0, False),
            (LEAD_IN, 3.0, False),  # soft bridge, shorter than the gap window
            (MUSIC, 2.0, False),
        ],
    )
    assert order == []


def test_quiet_passage_above_groove_bound_is_not_a_gap() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A long quiet passage (sparse bass, a fading tail) sits in the deadband
    # but keeps the level above plausible groove noise: still playing.
    order = drive(
        machine,
        [
            (MUSIC, 2.0, False),
            (QUIET_MUSIC, 10.0, False),
            (MUSIC, 2.0, False),
        ],
    )
    assert order == []


def test_quiet_tail_at_end_of_side_is_not_run_out() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # The last track's quiet ending must not read as the run-out groove; the
    # actual run-out (groove noise well below the bound) still must.
    order = drive(
        machine,
        [
            (MUSIC, 2.0, True),
            (QUIET_MUSIC, 10.0, True),  # quiet ending, still playing
            (SURFACE, 10.0, True),  # the real run-out groove
        ],
    )
    assert order == [TurntableState.RUN_OUT_GROOVE]


def test_stopped_when_true_silence_mid_side() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # Abrupt true silence while NOT at end of side → silence, then (since it
    # outlasts idle_confirm and has no surface noise) stopped, then idle.
    order = drive(
        machine,
        [
            (MUSIC, 0.5, False),
            (SILENCE, 9.0, False),  # > min_idle_silence_s, no surface noise
            (SILENCE, 9.0, False),
        ],
    )
    assert TurntableState.STOPPED in order
    assert order[0] is TurntableState.SILENCE


def drive_near_end(
    machine: Turntable, segments: Sequence[tuple[float, float]]
) -> list[TurntableState]:
    """Like drive(), but with near-track-end gap detection armed."""
    transitions: list[TurntableState] = []
    t = 0.0
    for level, seconds in segments:
        for _ in range(max(1, round(seconds / DT))):
            transition = machine.step(level, FLOOR, t, near_track_end=True)
            if transition is not None:
                transitions.append(transition.next)
            t += DT
    return transitions


def test_near_track_end_short_noisy_gap_detected() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A ~3s gap whose groove noise never reads quiet and even pops above the
    # music threshold: invisible to the strict rules, but near the track's
    # expected end the music-density collapse is a gap.
    order = drive_near_end(
        machine,
        [
            (MUSIC, 3.0),
            (LEAD_IN, 1.4),  # loud groove noise (deadband)
            (MUSIC, 0.1),  # a crackle pop
            (LEAD_IN, 1.5),
            (MUSIC, 3.0),  # next track
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_near_track_end_gap_is_judged_over_the_window_it_declares() -> None:
    """A 2.5s window over 100ms blocks holds 25 of them.

    Keeping the block that lands on the cutoff made it hold 26, which is 2.6s,
    and the extra block took a real gap measuring exactly the 0.2 bound to
    0.231. The one it cost was found by the overrun check instead, a track
    change reported thirteen seconds late for an identify call.
    """
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A track decaying into 2.0s of groove noise in the deadband: loud enough
    # that no strict rule sees quiet, and 20 of the window's 25 blocks. The
    # five that decayed fill the rest, at exactly the 0.2 bound.
    order = drive_near_end(
        machine, [(MUSIC, 3.0), (QUIET_MUSIC, 0.5), (LEAD_IN, 2.0), (MUSIC, 3.0)]
    )

    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_not_near_end_same_noisy_gap_stays_playing() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # The same short noisy dip mid-track must not read as a gap.
    order = drive(
        machine,
        [
            (MUSIC, 3.0, False),
            (LEAD_IN, 1.4, False),
            (MUSIC, 0.1, False),
            (LEAD_IN, 1.5, False),
            (MUSIC, 3.0, False),
        ],
    )
    assert order == []


def test_noisy_gap_mid_side_never_becomes_run_out() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # A long noisy gap mid-side (quiet track tail) must stay a gap until
    # music resumes; run-out is plausible only at the end of the side.
    order = drive(
        machine,
        [
            (MUSIC, 2.0, False),
            (SURFACE, 12.0, False),
            (MUSIC, 2.0, False),
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_needle_lift_after_noisy_gap_still_reaches_stopped() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # Noisy gap first, then true silence: the rolling window must notice the
    # change of character and confirm a stop without waiting out the noise.
    order = drive(
        machine,
        [
            (MUSIC, 2.0, False),
            (SURFACE, 10.0, False),  # noisy gap (undecided)
            (SILENCE, 20.0, False),  # needle lifted; settles to idle
        ],
    )
    assert order == [
        TurntableState.SILENCE,
        TurntableState.STOPPED,
        TurntableState.IDLE,
    ]


def test_run_out_requires_surface_noise_else_stopped() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # At end of side but true silence (no surface noise) → stopped, not run-out.
    order = drive(machine, [(MUSIC, 0.5, True), (SILENCE, 9.0, True)])
    assert TurntableState.RUN_OUT_GROOVE not in order
    assert TurntableState.STOPPED in order


def test_unlearned_floor_surface_noise_at_end_of_side_reads_stopped() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    # No learned floor (None): surface noise can't be told from true silence,
    # so the quiet stretch resolves to stopped instead of run-out.
    order = drive(machine, [(MUSIC, 0.5, True), (SURFACE, 9.0, True)], floor=None)
    assert order == [TurntableState.STOPPED]


def test_run_out_groove_settles_to_idle_without_learned_floor() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.RUN_OUT_GROOVE)
    order = drive(machine, [(SURFACE, 9.0, True)], floor=None)
    assert order == [TurntableState.IDLE]


def test_signal_that_never_becomes_music_gives_up_on_needle_down() -> None:
    machine = Turntable(TurntableConfig())

    order = drive(machine, [(LEAD_IN, 40.0, False)])

    assert order == [TurntableState.NEEDLE_DOWN, TurntableState.IDLE]


def test_unbroken_hum_raises_one_needle_down_and_no_more() -> None:
    machine = Turntable(TurntableConfig())

    order = drive(machine, [(LEAD_IN, 600.0, False)])

    assert order == [TurntableState.NEEDLE_DOWN, TurntableState.IDLE]


def test_music_still_starts_playing_over_a_signal_already_given_up_on() -> None:
    machine = Turntable(TurntableConfig())

    order = drive(machine, [(LEAD_IN, 40.0, False), (MUSIC, 5.0, False)])

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
    ]


def test_quiet_restores_belief_in_a_bare_signal() -> None:
    machine = Turntable(TurntableConfig())

    order = drive(
        machine,
        [
            (LEAD_IN, 40.0, False),  # hum: needle_down, then given up on
            (SILENCE, 1.0, False),  # the input goes properly quiet
            (LEAD_IN, 1.0, False),  # a fresh onset is believed again
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
    ]


# Shortened so the test doesn't have to drive 45 minutes of frames; must stay
# above max_needle_down_s, which the config validates.
BRIEF_SIDE = TurntableConfig(max_playing_s=60.0)


def test_music_that_never_gaps_gives_up_on_playing() -> None:
    machine = Turntable(BRIEF_SIDE)

    order = drive(machine, [(MUSIC, 70.0, False)])

    # A locked groove, or a line input left connected to something that isn't
    # the turntable: nothing else ends playing without the music stopping.
    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.IDLE,
    ]


def test_music_given_up_on_does_not_start_playing_again() -> None:
    machine = Turntable(BRIEF_SIDE)

    order = drive(machine, [(MUSIC, 600.0, False)])

    # Unlike a bare signal, more music is not evidence: it says exactly what
    # the machine already rejected.
    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.IDLE,
    ]


def test_quiet_restores_belief_in_music() -> None:
    machine = Turntable(BRIEF_SIDE)

    order = drive(
        machine,
        [
            (MUSIC, 70.0, False),  # gapless: playing, then given up on
            (SILENCE, 1.0, False),  # the needle is lifted
            (MUSIC, 5.0, False),  # the next record plays normally
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
    ]


def test_an_ordinary_gap_restarts_the_patience_for_a_side() -> None:
    machine = Turntable(BRIEF_SIDE)

    order = drive(
        machine,
        [
            (MUSIC, 40.0, False),  # most of the timeout, then a real gap
            (SURFACE, 2.0, False),
            (MUSIC, 40.0, False),  # the next track gets the whole window again
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
    ]


def test_a_decrescendo_at_end_of_side_does_not_stop_the_side() -> None:
    # A real session: the last track's long diminuendo sat in the deadband for
    # eight seconds, which the quiet timer counts as if it were groove noise,
    # and one dip below the floor ended the side while the orchestra was still
    # playing and about to swell back to -25 dBFS.
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    order = drive(
        machine,
        [
            (MUSIC, 2.0, True),
            (QUIET_MUSIC, 8.0, True),  # the diminuendo, still playing
            (SILENCE, 0.2, True),  # one dip to the floor
            (MUSIC, 4.0, True),  # and the music comes back
        ],
    )

    assert order == []


def test_a_decrescendo_that_really_ends_still_stops_the_side() -> None:
    machine = Turntable(TurntableConfig(), initial=TurntableState.PLAYING)
    order = drive(
        machine,
        [
            (MUSIC, 2.0, True),
            (QUIET_MUSIC, 8.0, True),
            (SILENCE, 10.0, True),  # the needle really did lift
        ],
    )

    assert TurntableState.STOPPED in order


def test_music_since_is_the_attack_not_the_confirmation() -> None:
    # The transition is reported a debounce after the music starts, and what
    # anchors a moment to music wants the start. On one reviewed side the
    # attack is 3.6 s before the transition that confirms it.
    machine = Turntable(TurntableConfig(), initial=TurntableState.SILENCE)
    t = 0.0
    for _ in range(20):  # 2 s of gap
        machine.step(SURFACE, FLOOR, t)
        t += DT
    attack = t
    transition = None
    while transition is None:
        transition = machine.step(MUSIC, FLOOR, t)
        t += DT

    assert machine.state is TurntableState.PLAYING
    assert machine.machine.music_since == pytest.approx(attack)
    # Which is the debounce earlier than the moment the machine concluded it.
    assert t - DT - attack >= TurntableConfig().min_playing_music_s


def test_music_since_is_absent_outside_playing() -> None:
    machine = Turntable(TurntableConfig())

    assert machine.machine.music_since is None
    drive(machine, [(LEAD_IN, 0.8, False), (MUSIC, 2.0, False)])
    assert machine.machine.music_since is not None
    drive(machine, [(SILENCE, 30.0, False)])
    assert machine.state is TurntableState.IDLE
    assert machine.machine.music_since is None
