from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from now_spinning.analyze.audio_signal import (
    AudioSignal,
    Classification,
    FloorAdoption,
    classify,
)
from now_spinning.analyze.turntable import (
    IntoPlaying,
    SideExpectation,
    SignalTurntable,
    TrackEndDensity,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio.clips import UnmixedClip
from now_spinning.audio.levels import LOWEST_LEVEL_DBFS
from now_spinning.config import TurntableConfig
from now_spinning.journal.reader import of_kind
from tests.fakes import unmixed_clip


def test_transition_order_over_a_whole_side() -> None:
    under_test = TurntableUnderTest(TurntableConfig())
    order = drive(
        under_test,
        [
            (LIFTED, 1.0, False),
            (LEAD_IN, 0.8, False),  # past min_needle_down_signal_s (0.5)
            (MUSIC, 2.0, False),  # past min_playing_music_s (1.5)
            (SURFACE, 2.0, False),  # under max_gap_silence_s (4)
            (MUSIC, 2.0, False),
            (SURFACE, 7.0, True),  # past min_run_out_silence_s (6)
            (LIFTED, 9.0, True),  # past min_idle_silence_s (8)
        ],
    )
    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
        TurntableState.RUN_OUT,
        TurntableState.IDLE,
    ]


def test_expected_silences_do_not_transition() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 0.5, False),
            (SURFACE, 3.0, False),
            (MUSIC, 2.0, False),
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_needle_drop_debounce_rejects_brief_blip() -> None:
    under_test = TurntableUnderTest(TurntableConfig())
    order = drive(
        under_test,
        [
            (LIFTED, 0.5, False),
            (LEAD_IN, 0.2, False),  # under min_needle_down_signal_s (0.5)
            (LIFTED, 1.0, False),
        ],
    )
    assert order == []
    assert under_test.state is TurntableState.IDLE


def test_needle_thump_does_not_start_playing() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.NEEDLE_DOWN
    )
    order = drive(
        under_test,
        [
            (MUSIC, 0.1, False),
            (LEAD_IN, 3.0, False),  # past max_music_dip_s (2)
            (MUSIC, 2.0, False),
        ],
    )
    assert order == [TurntableState.PLAYING]
    assert under_test.state is TurntableState.PLAYING


def test_music_dip_within_grace_keeps_accumulating() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.NEEDLE_DOWN
    )
    order = drive(
        under_test,
        [
            (MUSIC, 1.0, False),
            (LEAD_IN, 0.3, False),  # under max_music_dip_s (2)
            (MUSIC, 1.0, False),
        ],
    )
    assert order == [TurntableState.PLAYING]


FAINT_MUSIC = -55.0
"""Deadband, above max_groove_noise_dbfs (-66)."""
LEAD_IN = -68.0
"""Deadband, below max_groove_noise_dbfs (-66)."""
MUSIC = -30.0
"""Above min_music_dbfs (-44)."""
SURFACE = -80.0
"""At max_quiet_dbfs, above FLOOR plus noise_floor_margin_db (-89)."""

QUIET_MID_SIDE = [
    # 4.5 s: past max_gap_silence_s (4)
    pytest.param(
        [(MUSIC, 2.0, False), (LEAD_IN, 4.5, False), (MUSIC, 2.0, False)],
        [TurntableState.SILENCE, TurntableState.PLAYING],
        id="noisy-gap-that-never-reaches-silence",
    ),
    # 3 s: under max_gap_silence_s (4)
    pytest.param(
        [(MUSIC, 2.0, False), (LEAD_IN, 3.0, False), (MUSIC, 2.0, False)],
        [],
        id="brief-deadband-dip",
    ),
    pytest.param(
        [(MUSIC, 2.0, False), (FAINT_MUSIC, 10.0, False), (MUSIC, 2.0, False)],
        [],
        id="quiet-passage-above-the-groove-bound",
    ),
    pytest.param(
        [
            (MUSIC, 3.0, False),
            (LEAD_IN, 1.4, False),
            (MUSIC, 0.1, False),
            (LEAD_IN, 1.5, False),
            (MUSIC, 3.0, False),
        ],
        [],
        id="short-noisy-gap-not-near-the-track-end",
    ),
    # 12 s: past min_run_out_silence_s (6) and min_idle_silence_s (8)
    pytest.param(
        [(MUSIC, 2.0, False), (SURFACE, 12.0, False), (MUSIC, 2.0, False)],
        [TurntableState.SILENCE, TurntableState.PLAYING],
        id="long-noisy-gap-never-becomes-run-out",
    ),
]


@pytest.mark.parametrize("segments,expected", QUIET_MID_SIDE)
def test_a_silence_mid_side_is_a_gap_only_on_the_strict_rules(
    segments: Sequence[tuple[float, float, bool]], expected: list[TurntableState]
) -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    assert drive(under_test, segments) == expected


def test_quiet_tail_at_end_of_side_is_not_run_out() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 2.0, True),
            (FAINT_MUSIC, 10.0, True),
            (SURFACE, 10.0, True),
        ],
    )
    assert order == [TurntableState.RUN_OUT]


def test_stopped_when_true_silence_mid_side() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 0.5, False),
            (LIFTED, 9.0, False),
            (LIFTED, 9.0, False),
        ],
    )
    assert TurntableState.STOPPED in order
    assert order[0] is TurntableState.SILENCE


def test_near_track_end_short_noisy_gap_detected() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive_near_end(
        under_test,
        [
            (MUSIC, 3.0),
            (LEAD_IN, 1.4),
            (MUSIC, 0.1),  # one block of the 2.2 s window's 22: under the 0.08 bound
            (LEAD_IN, 1.5),
            (MUSIC, 3.0),
        ],
    )
    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_near_track_end_gap_is_judged_over_the_window_it_declares() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    # 0.4 s of faint music is 4 of the 2.2 s window's 22 blocks: under the 0.2
    # bound, which a window one block wider would miss.
    order = drive_near_end(
        under_test, [(MUSIC, 3.0), (FAINT_MUSIC, 0.4), (LEAD_IN, 1.8), (MUSIC, 3.0)]
    )

    assert order == [TurntableState.SILENCE, TurntableState.PLAYING]


def test_a_gap_too_noisy_to_count_is_measured_by_its_quietest_window() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    order = drive_near_end(
        under_test, [(MUSIC, 3.0), (FAINT_MUSIC, 1.1), (LEAD_IN, 1.1), (MUSIC, 3.0)]
    )

    assert order == []
    assert under_test.turntable.track_end_density == TrackEndDensity(
        music=0.0, audible=0.5
    )


def test_a_near_gap_is_measured_over_a_passage_with_less_music() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    drive_near_end(
        under_test,
        [
            (MUSIC, 3.0),
            (FAINT_MUSIC, 3.0),  # no music, but nothing a gap could be
            (MUSIC, 3.0),
            (LEAD_IN, 1.6),  # 16 of the 2.2 s window's 22 blocks
            (MUSIC, 3.0),
        ],
    )

    assert under_test.turntable.track_end_density == TrackEndDensity(
        music=6 / 22, audible=6 / 22
    )


def test_needle_lift_after_noisy_gap_still_reaches_stopped() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 2.0, False),
            (SURFACE, 10.0, False),
            (LIFTED, 20.0, False),
        ],
    )
    assert order == [
        TurntableState.SILENCE,
        TurntableState.STOPPED,
        TurntableState.IDLE,
    ]


def test_run_out_requires_surface_noise_else_stopped() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(under_test, [(MUSIC, 0.5, True), (LIFTED, 9.0, True)])
    assert TurntableState.RUN_OUT not in order
    assert TurntableState.STOPPED in order


def test_unadopted_floor_surface_noise_at_end_of_side_reads_stopped() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(under_test, [(MUSIC, 0.5, True), (SURFACE, 9.0, True)], floor=None)
    assert order == [TurntableState.STOPPED]


def test_a_long_silence_over_surface_noise_is_the_run_out_even_mid_side() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(under_test, [(MUSIC, 0.5, False), (SURFACE, 70.0, False)])
    assert order == [TurntableState.SILENCE, TurntableState.RUN_OUT]


def test_a_silence_shorter_than_the_bound_stays_a_gap_mid_side() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(under_test, [(MUSIC, 0.5, False), (SURFACE, 50.0, False)])
    assert order == [TurntableState.SILENCE]


def test_run_out_returns_to_idle_without_adopted_floor() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.RUN_OUT
    )
    order = drive(under_test, [(SURFACE, 9.0, True)], floor=None)
    assert order == [TurntableState.IDLE]


def test_a_signal_that_never_becomes_music_gives_up_and_is_not_believed_again() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    order = drive(under_test, [(LEAD_IN, 90.0, False)])  # three times max_needle_down_s

    assert order == [TurntableState.NEEDLE_DOWN, TurntableState.IDLE]


def test_music_still_starts_playing_over_a_signal_already_given_up_on() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    order = drive(under_test, [(LEAD_IN, 40.0, False), (MUSIC, 5.0, False)])

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
    ]


def test_quiet_restores_belief_in_a_bare_signal() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    order = drive(
        under_test,
        [
            (LEAD_IN, 40.0, False),
            (LIFTED, 1.0, False),
            (LEAD_IN, 1.0, False),
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
    ]


def test_music_that_never_gaps_gives_up_on_playing_and_does_not_start_again() -> None:
    under_test = TurntableUnderTest(BRIEF_SIDE)

    order = drive(under_test, [(MUSIC, 180.0, False)])  # three times max_playing_s

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.IDLE,
    ]


def test_quiet_restores_belief_in_music() -> None:
    under_test = TurntableUnderTest(BRIEF_SIDE)

    order = drive(
        under_test,
        [
            (MUSIC, 70.0, False),
            (LIFTED, 1.0, False),
            (MUSIC, 5.0, False),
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
    under_test = TurntableUnderTest(BRIEF_SIDE)

    order = drive(
        under_test,
        [
            (MUSIC, 40.0, False),
            (SURFACE, 2.0, False),
            (MUSIC, 40.0, False),
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
    ]


BRIEF_SIDE = TurntableConfig(max_playing_s=60.0)
"""Must exceed max_needle_down_s (30)."""


def test_a_decrescendo_at_end_of_side_does_not_stop_the_side() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 2.0, True),
            (FAINT_MUSIC, 8.0, True),  # as long as min_idle_silence_s
            (LIFTED, 0.2, True),
            (MUSIC, 4.0, True),
        ],
    )

    assert order == []


def test_a_decrescendo_that_really_ends_still_stops_the_side() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    order = drive(
        under_test,
        [
            (MUSIC, 2.0, True),
            (FAINT_MUSIC, 8.0, True),
            (LIFTED, 10.0, True),
        ],
    )

    assert TurntableState.STOPPED in order


def test_music_since_is_the_attack_not_the_confirmation() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    attack = _played(under_test, [SURFACE] * 20, start=0.0)

    transition, at = _until_transition(under_test, MUSIC, start=attack)

    assert under_test.state is TurntableState.PLAYING
    assert isinstance(transition, IntoPlaying)
    assert transition.music_since == pytest.approx(attack)
    assert at - attack >= TurntableConfig().min_playing_music_s


def test_a_transition_is_handed_over_before_it_is_journaled(
    journal_file: Path,
) -> None:
    under_test = TurntableUnderTest()
    written_when_handed: list[int] = []

    def before_journaled(_: TurntableTransition) -> None:
        written_when_handed.append(len(of_kind(journal_file, "turntable.transitioned")))

    _until_transition(under_test, MUSIC, start=0.0, before_journaled=before_journaled)

    assert written_when_handed == [0]


def test_music_resuming_after_a_faint_intro_began_with_the_intro() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    t = _played(under_test, [SURFACE] * 20, start=0.0)
    intro = t

    t = _played(under_test, [FAINT_MUSIC] * 50, start=t)
    transition, _ = _until_transition(under_test, MUSIC, start=t)

    assert isinstance(transition, IntoPlaying)
    assert transition.music_since == pytest.approx(intro)


def test_a_quiet_block_between_a_faint_stretch_and_the_music_ends_the_intro() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    t = _played(under_test, [FAINT_MUSIC] * 30 + [SURFACE] * 5, start=0.0)
    attack = t

    transition, _ = _until_transition(under_test, MUSIC, start=t)

    assert isinstance(transition, IntoPlaying)
    assert transition.music_since == pytest.approx(attack)


def _played(
    under_test: TurntableUnderTest, levels: list[float], *, start: float
) -> float:
    t = start
    for level in levels:
        under_test.step(level, FLOOR, t)
        t += DT
    return t


DT = 0.1
"""One block at the default block_ms."""


def _until_transition(
    under_test: TurntableUnderTest,
    level: float,
    *,
    start: float,
    block_s: float = DT,
    near_track_end: bool = False,
    before_journaled: Callable[[TurntableTransition], None] = lambda _: None,
) -> tuple[TurntableTransition, float]:
    """The first transition at ``level`` and the time of the block that made
    it, failing after a quarter hour of blocks."""
    t = start
    for _ in range(round(_TRANSITION_TIMEOUT_S / block_s)):
        transition = under_test.step(
            level,
            FLOOR,
            t,
            near_track_end=near_track_end,
            before_journaled=before_journaled,
        )
        if transition is not None:
            return transition, t
        t += block_s
    pytest.fail(f"no transition within {_TRANSITION_TIMEOUT_S} s")


_TRANSITION_TIMEOUT_S = 900.0


def test_only_a_transition_into_playing_carries_where_the_music_began() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    transitions = drive_transitions(
        under_test, [(LEAD_IN, 0.8, False), (MUSIC, 2.0, False), (LIFTED, 30.0, False)]
    )

    assert under_test.state is TurntableState.IDLE
    assert [
        (transition.to_state, isinstance(transition, IntoPlaying))
        for transition in transitions
    ] == [
        (TurntableState.NEEDLE_DOWN, False),
        (TurntableState.PLAYING, True),
        (TurntableState.SILENCE, False),
        (TurntableState.STOPPED, False),
        (TurntableState.IDLE, False),
    ]


def test_a_deadband_gap_right_after_a_resume_is_still_a_gap() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # The music ends on the block that confirms the resume, so the deadband
    # rule has only that block's moment to measure absence from.
    order = drive(under_test, [(MUSIC, 1.6, False), (LEAD_IN, 60.0, False)])

    assert order == [TurntableState.PLAYING, TurntableState.SILENCE]


def test_a_lifted_needle_is_judged_over_a_whole_window() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # One block at the floor right after the window restarts at
    # min_idle_silence_s is not a lifted needle.
    order = drive(
        under_test,
        [(SURFACE, 8.2, False), (LIFTED, 0.1, False), (SURFACE, 10.0, False)],
    )

    assert order == []
    assert under_test.state is TurntableState.SILENCE


def test_a_window_mostly_at_the_floor_closing_on_a_faint_intro_is_not_a_lift(
    journal_file: Path,
) -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # The intro starts 1.6 s before the min_idle_silence_s window closes:
    # 16 of its 80 blocks are off the floor. The window stays open until the
    # intro fills half of it.
    order = drive(
        under_test,
        [(LIFTED, 6.4, False), (FAINT_MUSIC, 10.0, False), (MUSIC, 2.0, False)],
    )

    assert order == [TurntableState.PLAYING]
    first_window = of_kind(journal_file, "turntable.window_closed")[0]
    assert first_window["off_the_floor"] == pytest.approx(0.5, abs=0.02)


def test_a_faint_intro_arriving_as_the_window_closes_fills_half_of_it_in_time() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # The intro starts 0.3 s before the min_idle_silence_s window closes.
    order = drive(
        under_test,
        [(LIFTED, 7.7, False), (FAINT_MUSIC, 10.0, False), (MUSIC, 2.0, False)],
    )

    assert order == [TurntableState.PLAYING]


def test_noise_that_keeps_every_tail_off_the_floor_is_a_lift_by_twice_the_window() -> (
    None
):
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # Three clicks in every second, so each tail and each window is 30% off the
    # floor, for a second past twice the min_idle_silence_s window.
    order = drive(under_test, [(SURFACE, 0.3, False), (LIFTED, 0.7, False)] * 17)

    assert order == [TurntableState.STOPPED]


def test_no_signal_after_a_needle_landing_is_no_time_toward_adopting_any_floor() -> (
    None
):
    turntable_config = TurntableConfig()
    under_test = TurntableUnderTest(turntable_config)

    drive(
        under_test,
        [
            (LIFTED, 1.0, False),
            (LEAD_IN, 0.2, False),
            (NO_SIGNAL, 4.0, False),
            (SURFACE, turntable_config.max_needle_down_s - 1.0, False),
        ],
    )

    assert under_test.audio_signal.adoptions[-1] is FloorAdoption.QUIETER


def test_a_click_as_a_lifted_needles_window_closes_is_still_a_lift() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # The min_idle_silence_s window closes on the click, its 82nd block.
    order = drive(under_test, [(LIFTED, 8.1, False), (SURFACE, 0.1, False)])

    assert order == [TurntableState.STOPPED]


def test_the_floor_only_falls_while_a_needle_may_rest_in_a_lead_in(
    journal_file: Path,
) -> None:
    turntable_config = TurntableConfig()
    under_test = TurntableUnderTest(turntable_config)

    # A needle landing, then groove noise as quiet as a lifted needle's.
    drive(
        under_test,
        [
            (LIFTED, 1.0, False),
            (LEAD_IN, 0.2, False),
            (SURFACE, turntable_config.max_needle_down_s + 1.0, False),
        ],
    )

    assert under_test.state is TurntableState.IDLE
    assert under_test.audio_signal.adoptions[0] is FloorAdoption.ANY
    assert under_test.audio_signal.adoptions[20] is FloorAdoption.QUIETER
    assert under_test.audio_signal.adoptions[-1] is FloorAdoption.ANY
    assert [raw["adoption"] for raw in of_kind(journal_file, "floor.adoption")] == [
        "any",
        "quieter",
        "any",
    ]


def test_a_run_out_adopts_its_groove_noise_however_recent_the_music() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    drive(under_test, [(MUSIC, 2.0, True), (SURFACE, 7.0, True)])

    assert under_test.state is TurntableState.RUN_OUT
    assert under_test.audio_signal.adoptions[-1] is FloorAdoption.ANY


def test_music_over_a_rejected_signal_is_debounced_once() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    transitions = drive_transitions(
        under_test, [(LEAD_IN, 40.0, False), (MUSIC, 5.0, False)]
    )

    playing = [t for t in transitions if isinstance(t, IntoPlaying)]
    assert len(playing) == 1
    assert playing[0].music_since == pytest.approx(40.0)


def test_a_record_played_over_a_rejected_signal_clears_the_rejection() -> None:
    under_test = TurntableUnderTest(TurntableConfig())

    # The run-out returns to idle on its last quiet block, so no quiet block
    # reaches idle before the next lead-in.
    order = drive(
        under_test,
        [
            (LEAD_IN, 40.0, False),
            (MUSIC, 5.0, False),
            (SURFACE, 7.0, True),
            (LIFTED, 7.1, True),
            (LEAD_IN, 2.0, False),
        ],
    )

    assert order == [
        TurntableState.NEEDLE_DOWN,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        TurntableState.RUN_OUT,
        TurntableState.IDLE,
        TurntableState.NEEDLE_DOWN,
    ]


class TurntableUnderTest:
    def __init__(
        self,
        turntable_config: TurntableConfig | None = None,
        *,
        initial_state: TurntableState = TurntableState.IDLE,
    ):
        turntable_config = turntable_config or TurntableConfig()
        self.audio_signal = _ScriptedSignal(turntable_config)
        self.turntable = SignalTurntable(
            turntable_config, self.audio_signal, initial_state=initial_state
        )

    @property
    def state(self) -> TurntableState:
        return self.turntable.state

    def step(
        self,
        level: float,
        floor: float | None,
        now: float,
        *,
        at_end_of_side: bool = False,
        near_track_end: bool = False,
        before_journaled: Callable[[TurntableTransition], None] = lambda _: None,
    ) -> TurntableTransition | None:
        self.audio_signal.level = level
        self.audio_signal.floor = floor
        return self.turntable.step(
            now,
            side_expectation=SideExpectation(
                at_end_of_side=at_end_of_side, near_track_end=near_track_end
            ),
            before_journaled=before_journaled,
        )


class _ScriptedSignal(AudioSignal):
    def __init__(self, turntable_config: TurntableConfig):
        self._turntable_config = turntable_config
        self.level = LIFTED
        self.floor: float | None = FLOOR
        self.adoptions: list[FloorAdoption] = []

    def classify(self, now: float, *, adoption: FloorAdoption) -> Classification:
        self.adoptions.append(adoption)
        return classify(self.level, self.floor, self._turntable_config)

    def clip(self, seconds: float) -> UnmixedClip:
        return unmixed_clip()

    def flush(self) -> None:
        pass


LIFTED = -110.0
"""Below FLOOR: a lifted needle."""
FLOOR = -95.0


def drive(
    under_test: TurntableUnderTest,
    segments: Sequence[tuple[float, float, bool]],
    floor: float | None = FLOOR,
) -> list[TurntableState]:
    return [
        transition.to_state
        for transition in drive_transitions(under_test, segments, floor)
    ]


def drive_transitions(
    under_test: TurntableUnderTest,
    segments: Sequence[tuple[float, float, bool]],
    floor: float | None = FLOOR,
) -> list[TurntableTransition]:
    """Feed (level, seconds, at_end_of_side) segments and collect the transitions."""
    transitions: list[TurntableTransition] = []
    t = 0.0
    for level, seconds, at_end in segments:
        steps = max(1, round(seconds / DT))
        for _ in range(steps):
            transition = under_test.step(level, floor, t, at_end_of_side=at_end)
            if transition is not None:
                transitions.append(transition)
            t += DT
    return transitions


def drive_near_end(
    under_test: TurntableUnderTest, segments: Sequence[tuple[float, float]]
) -> list[TurntableState]:
    transitions: list[TurntableState] = []
    t = 0.0
    for level, seconds in segments:
        for _ in range(max(1, round(seconds / DT))):
            transition = under_test.step(level, FLOOR, t, near_track_end=True)
            if transition is not None:
                transitions.append(transition.to_state)
            t += DT
    return transitions


@pytest.mark.parametrize(
    ("quiet", "at_the_floor"),
    [(LIFTED, True), (FLOOR + 4.0, False), (SURFACE, False)],
    ids=["lifted", "a quiet groove near the floor", "surface noise"],
)
def test_a_resume_says_whether_the_silence_reached_the_floor(
    quiet: float, at_the_floor: bool
) -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    t = _played(under_test, [quiet] * 20, start=0.0)

    transition, _ = _until_transition(under_test, MUSIC, start=t)

    assert isinstance(transition, IntoPlaying)
    assert transition.at_the_floor is at_the_floor


def test_no_signal_mid_track_does_not_end_the_track() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    order = drive(
        under_test,
        [(MUSIC, 1.0, False), (NO_SIGNAL, 3.0, False), (MUSIC, 1.0, False)],
    )

    assert order == []


def test_no_signal_in_a_gap_is_not_a_lift() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    t = _played(under_test, [SURFACE] * 5 + [NO_SIGNAL] * 20, start=0.0)

    transition, _ = _until_transition(under_test, MUSIC, start=t)

    assert isinstance(transition, IntoPlaying)
    assert not transition.at_the_floor


def test_music_after_no_signal_is_dated_on_the_time_base() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )
    attack = _played(under_test, [SURFACE] * 20 + [NO_SIGNAL] * 30, start=0.0)

    transition, _ = _until_transition(under_test, MUSIC, start=attack)

    assert isinstance(transition, IntoPlaying)
    assert transition.music_since == pytest.approx(attack)


@pytest.mark.parametrize(
    ("no_signal_s", "order"),
    [(4.5, []), (6.0, [TurntableState.SILENCE])],
    ids=["within the cap", "past the cap"],
)
def test_zeros_past_the_cap_count_as_quiet(
    no_signal_s: float, order: list[TurntableState]
) -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )

    assert (
        drive(under_test, [(MUSIC, 1.0, False), (NO_SIGNAL, no_signal_s, False)])
        == order
    )


NO_SIGNAL = LOWEST_LEVEL_DBFS
"""Digital zeros: the source delivered nothing."""


def test_a_click_after_a_lifted_needle_is_not_the_run_out() -> None:
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.SILENCE
    )

    # The first min_idle_silence_s window is just over half noisy, and the
    # side's end arrives with a click right after it restarts.
    order = drive(
        under_test,
        [
            (SURFACE, 4.5, False),
            (LIFTED, 3.5, False),
            (SURFACE, 0.1, True),
            (LIFTED, 16.5, True),
        ],
    )

    assert order == [TurntableState.STOPPED, TurntableState.IDLE]


@pytest.mark.parametrize("elapsed_s", [0.0, 300.0, 1234.5, 1800.0])
def test_a_track_end_gap_is_found_at_the_same_block_however_far_along_the_time_base(
    elapsed_s: float,
) -> None:
    # 60 ms blocks put the window's 90% mark on a block boundary, where a
    # float comparison tips by how far the time base has accumulated.
    block_s = 0.06
    under_test = TurntableUnderTest(
        TurntableConfig(), initial_state=TurntableState.PLAYING
    )
    t = 0.0
    for _ in range(round(elapsed_s / block_s)):
        t += block_s
    under_test.step(MUSIC, FLOOR, t, near_track_end=True)
    t += block_s

    _, at = _until_transition(
        under_test, LEAD_IN, start=t, block_s=block_s, near_track_end=True
    )

    assert at - t == pytest.approx(32 * block_s)
