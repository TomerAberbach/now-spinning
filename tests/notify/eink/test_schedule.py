"""The refresh schedule, as pure functions of a panel state and a moment: no
panel, no clock, no worker."""

from typing import Any

import pytest

from now_spinning.config import EinkConfig
from now_spinning.notify.eink.schedule import (
    Draw,
    Full,
    PanelState,
    Partial,
    RefreshPolicy,
    Skip,
    SkipReason,
    Sleep,
    Timed,
    Timer,
    bar_advancing,
    bar_interval_s,
)
from now_spinning.notify.eink.screen import (
    Blank,
    Card,
    Drawable,
    PlayNext,
    Progress,
    Screen,
    Status,
    StatusKind,
    bar,
)

POLICY = RefreshPolicy()
CONFIG = EinkConfig(min_progress_refresh_s=30)
SIX_MINUTES_MS = 360_000


def card(
    elapsed_ms: int = 90_000, duration_ms: int | None = SIX_MINUTES_MS, **overrides: Any
) -> Card:
    """A now-playing card, with a bar wherever it has a running time."""
    fields: dict[str, Any] = dict(
        title="Gloria's Step",
        artist="Bill Evans",
        album="Sunday at the Village Vanguard",
        side="A",
        number="2",
        progress=Progress(elapsed_ms, duration_ms) if duration_ms else None,
        up_next=None,
    )
    return Card(**{**fields, **overrides})


END_OF_SIDE = Status(StatusKind.END_OF_SIDE)
PLAY_NEXT = Status(
    StatusKind.END_OF_SIDE, play_next=PlayNext(artist="Chet Baker", title="Sings")
)
UNIDENTIFIED = Status(StatusKind.UNIDENTIFIED)
NEEDLE_DOWN = Status(StatusKind.NEEDLE_DOWN)


def showing(screen: Drawable, at: float = 0.0, **fields: Any) -> PanelState:
    """A state whose panel drew ``screen`` at ``at``."""
    return PanelState(painted=Timed(screen, at), awake_since=at, **fields)


def refresh_for(
    state: PanelState, screen: Drawable, now: float = 0.0, *, force: bool = False
) -> Full | Partial | Skip:
    return state.refresh_for(
        screen, now, force=force, frame_has_strip=bar(screen) is not None, policy=POLICY
    )


def timers(state: PanelState, now: float = 0.0) -> list[Timer]:
    return state.timers(now, policy=POLICY, config=CONFIG)


def ticked_to_ms(timer: Timer) -> int:
    """How far the bar on a tick's screen has run."""
    assert isinstance(timer.job, Draw) and timer.job.ticks
    progress = bar(timer.job.screen)
    assert progress is not None
    return progress.elapsed_ms


# -- which refresh --------------------------------------------------------------


@pytest.mark.parametrize(
    "state,screen,refresh",
    [
        (PanelState(), card(), Full()),
        (showing(card(0)), card(90_000), Partial()),
        (showing(card(90_000)), card(90_400), Skip(SkipReason.UNCHANGED)),
        (showing(card(90_000)), card(30_000), Full()),
        (showing(card()), card(title="Solar"), Full()),
        (showing(card(0), asleep=True), card(90_000), Full()),
        (showing(card(0), partials=POLICY.max_partials), card(90_000), Full()),
        (showing(NEEDLE_DOWN), card(), Full()),
        (showing(card()), NEEDLE_DOWN, Full()),
    ],
    ids=[
        "the first paint is full",
        "the bar only grew: the strip alone",
        "the same second on the bar changes nothing",
        "a backward jump flashes",
        "a track change flashes",
        "a sleeping panel lost the base a partial builds on",
        "the ghost-clear cap flashes",
        "a card after a status flashes",
        "a status after a card flashes",
    ],
)
def test_the_refresh_a_screen_gets(
    state: PanelState, screen: Drawable, refresh: Full | Partial | Skip
) -> None:
    assert refresh_for(state, screen) == refresh


def test_a_partial_needs_a_strip_in_the_frame_to_write() -> None:
    state = showing(card(0))

    refresh = state.refresh_for(
        card(90_000), 0.0, force=False, frame_has_strip=False, policy=POLICY
    )

    assert refresh == Full()


def test_a_forced_draw_is_full_even_where_nothing_changed() -> None:
    state = showing(card())

    assert refresh_for(state, card(), force=True) == Full()


@pytest.mark.parametrize(
    "standing,hold_s",
    [(END_OF_SIDE, POLICY.end_of_side_hold_s), (PLAY_NEXT, POLICY.play_next_hold_s)],
    ids=["end of side", "a record to play next"],
)
def test_a_standing_screen_refuses_a_blank_until_its_hold_elapses(
    standing: Status, hold_s: float
) -> None:
    state = showing(standing, at=100.0)

    assert refresh_for(state, Blank(), now=100.0 + hold_s - 1) == Skip(
        SkipReason.STANDING
    )
    assert refresh_for(state, Blank(), now=100.0 + hold_s) == Full()
    assert state.standing_until(POLICY) == 100.0 + hold_s


def test_a_standing_screen_is_replaced_at_once_by_anything_but_a_blank() -> None:
    state = showing(END_OF_SIDE, at=100.0)

    assert refresh_for(state, NEEDLE_DOWN, now=101.0) == Full()


def test_a_status_that_reports_a_state_does_not_stand() -> None:
    state = showing(NEEDLE_DOWN)

    assert state.standing_until(POLICY) is None
    assert refresh_for(state, Blank(), now=0.0) == Full()


# -- transitions ----------------------------------------------------------------


def test_a_paint_counts_partials_until_a_full_one_clears_them() -> None:
    state = PanelState()

    in_part = state.after_paint(card(0), 1.0, in_part=True).after_paint(
        card(30_000), 2.0, in_part=True
    )
    flashed = in_part.after_paint(card(60_000), 3.0, in_part=False)

    assert in_part.partials == 2
    assert flashed.partials == 0


def test_a_paint_wakes_the_panel_and_supersedes_what_was_held_back() -> None:
    state = showing(NEEDLE_DOWN, asleep=True).deferring(UNIDENTIFIED, 5.0)

    painted = state.after_paint(card(), 10.0, in_part=False)

    assert painted.showing == card()
    assert painted.deferred is None
    assert not painted.asleep
    assert painted.awake_since == 10.0


def test_a_screen_that_changed_nothing_still_supersedes_the_held_screen() -> None:
    state = showing(card()).deferring(UNIDENTIFIED, 5.0)
    refresh = refresh_for(state, card())
    assert isinstance(refresh, Skip)

    assert state.after_skip(refresh).deferred is None


def test_a_refused_blank_leaves_the_held_screen_held() -> None:
    state = showing(END_OF_SIDE).deferring(UNIDENTIFIED, 5.0)
    refresh = refresh_for(state, Blank())
    assert isinstance(refresh, Skip)

    assert state.after_skip(refresh).deferred == Timed(UNIDENTIFIED, 5.0)


# -- running a held bar out -----------------------------------------------------


@pytest.mark.parametrize(
    "drawn,completed",
    [
        (card(355_000), card(SIX_MINUTES_MS)),
        (card(180_000), None),
        (card(SIX_MINUTES_MS), None),
        (card(duration_ms=None), None),
        (NEEDLE_DOWN, None),
    ],
    ids=[
        "a bar near its end is filled",
        "a bar far from its end may still name the track playing",
        "a bar already full",
        "no bar",
        "no card",
    ],
)
def test_music_returning_unidentified_runs_a_nearly_finished_bar_out(
    drawn: Drawable, completed: Card | None
) -> None:
    assert showing(drawn).bar_completion() == completed


# -- timers ---------------------------------------------------------------------


def test_a_blank_panel_that_slept_waits_for_an_event_alone() -> None:
    assert timers(PanelState(asleep=True)) == []


def test_a_static_screen_sleeps_a_grace_after_it_was_drawn() -> None:
    state = showing(NEEDLE_DOWN, at=100.0)

    assert timers(state) == [Timer(100.0 + POLICY.sleep_grace_s, Sleep())]


def test_a_sleeping_panel_redraws_what_it_holds_against_burn_in() -> None:
    state = showing(NEEDLE_DOWN, at=100.0, asleep=True)

    assert timers(state) == [
        Timer(
            100.0 + POLICY.anti_burn_in_s,
            Draw(NEEDLE_DOWN, cause="anti_burn_in", force=True),
        )
    ]


@pytest.mark.parametrize(
    "held,grace_s",
    [
        (UNIDENTIFIED, POLICY.unidentified_grace_s),
        (END_OF_SIDE, POLICY.side_ending_grace_s),
    ],
    ids=["an unidentified track", "a side ending"],
)
def test_a_held_screen_is_drawn_on_its_own_grace(held: Status, grace_s: float) -> None:
    state = showing(card()).deferring(held, 50.0)

    assert timers(state)[0] == Timer(
        50.0 + grace_s, Draw(held, cause="grace", force=True)
    )


def test_a_standing_screen_is_followed_by_a_blank_when_its_hold_elapses() -> None:
    state = showing(PLAY_NEXT, at=100.0)

    assert timers(state)[0] == Timer(
        100.0 + POLICY.play_next_hold_s, Draw(Blank(), cause="hold_elapsed")
    )


def test_timers_take_precedence_in_a_fixed_order() -> None:
    """A held screen's grace before a standing screen's hold, before the
    bar's tick, before the sleep, whatever order they come due in."""
    state = (
        showing(card(0), at=0.0)
        .arrived(card(0), 0.0)
        .deferring(END_OF_SIDE, 0.0)
        .after_paint(PLAY_NEXT, 0.0, in_part=False)
        .deferring(END_OF_SIDE, 0.0)
    )

    assert [type(t.job) for t in timers(state)] == [Draw, Draw, Draw, Sleep]
    assert [t.job.cause for t in timers(state) if isinstance(t.job, Draw)] == [
        "grace",
        "hold_elapsed",
        "tick",
    ]


def test_the_due_timer_is_the_first_in_precedence_whose_moment_has_come() -> None:
    state = showing(END_OF_SIDE, at=0.0).deferring(UNIDENTIFIED, 0.0)
    grace_s = POLICY.unidentified_grace_s

    before = state.due(grace_s - 1, policy=POLICY, config=CONFIG)
    due = state.due(grace_s, policy=POLICY, config=CONFIG)

    assert before is None
    assert due is not None and due.job == Draw(UNIDENTIFIED, cause="grace", force=True)


# -- the bar's ticks ------------------------------------------------------------


def test_the_bar_ticks_an_interval_after_it_arrived_with_the_bar_as_it_will_stand() -> (
    None
):
    arrived = card(0)
    state = (
        PanelState().arrived(arrived, 100.0).after_paint(arrived, 100.0, in_part=False)
    )
    interval = bar_interval_s(
        config=CONFIG, policy=POLICY, showing=arrived, elapsed_s=0, partials=0
    )

    [tick, _sleep] = timers(state, now=100.0)

    assert tick.at == 100.0 + interval
    assert ticked_to_ms(tick) == int(interval * 1000)


def test_a_turn_that_comes_late_ticks_the_bar_to_where_it_is_now() -> None:
    arrived = card(0)
    state = (
        PanelState().arrived(arrived, 100.0).after_paint(arrived, 100.0, in_part=False)
    )

    [tick, _sleep] = timers(state, now=200.0)

    assert ticked_to_ms(tick) == 100_000


def test_a_tick_that_drew_nothing_still_moves_the_cadence_on() -> None:
    """Otherwise the worker would turn without pause on a tick that is due
    and changes nothing."""
    arrived = card(0)
    state = (
        PanelState().arrived(arrived, 100.0).after_paint(arrived, 100.0, in_part=False)
    )
    [first, _] = timers(state, now=100.0)

    [next_tick, _] = timers(state.ticked(first.at), now=first.at)

    assert next_tick.at > first.at


def test_a_bar_drawn_full_has_no_tick_so_the_panel_can_sleep() -> None:
    arrived = card(0)
    state = (
        PanelState()
        .arrived(arrived, 0.0)
        .after_paint(card(SIX_MINUTES_MS), 0.0, in_part=True)
    )

    assert [type(t.job) for t in timers(state)] == [Sleep]


def test_a_bar_switched_off_never_ticks() -> None:
    arrived = card(0)
    state = PanelState().arrived(arrived, 0.0).after_paint(arrived, 0.0, in_part=False)

    assert [
        type(t.job)
        for t in state.timers(
            0.0, policy=POLICY, config=EinkConfig(min_progress_refresh_s=0)
        )
    ] == [Sleep]


# -- bar pacing -----------------------------------------------------------------


@pytest.mark.parametrize(
    "showing,config,advancing",
    [
        (card(), EinkConfig(), True),
        (Blank(), EinkConfig(), False),
        (card(duration_ms=None), EinkConfig(), False),  # no running time, no bar
        (card(), EinkConfig(min_progress_refresh_s=0), False),  # bar disabled
    ],
    ids=["a bar", "no bar", "no running time", "disabled"],
)
def test_the_bar_advances_only_on_a_screen_that_has_one(
    showing: Screen, config: EinkConfig, advancing: bool
) -> None:
    assert bar_advancing(config=config, showing=showing, painted=None) is advancing


def test_a_bar_drawn_full_stops_ticking_so_the_panel_can_sleep() -> None:
    playing = card(0, 200_000)
    halfway = card(100_000, 200_000)
    at_the_end = card(200_000, 200_000)

    assert bar_advancing(config=EinkConfig(), showing=playing, painted=halfway)
    # Elapsed is clamped into the running time, so every later tick renders the
    # identical screen. Ticking on would hold the panel awake for the rest of
    # the track redrawing what cannot change.
    assert not bar_advancing(config=EinkConfig(), showing=playing, painted=at_the_end)


def interval_for(duration_ms: int, *, partials: int = 0) -> float:
    """How often a track of this length ticks, that many partials in."""
    return bar_interval_s(
        config=CONFIG,
        policy=POLICY,
        showing=card(0, duration_ms),
        elapsed_s=0.0,
        partials=partials,
    )


def test_a_track_that_fits_the_partial_budget_keeps_the_configured_cadence() -> None:
    assert interval_for(SIX_MINUTES_MS) == 30


def test_a_long_track_stretches_its_ticks_to_fit_the_partial_budget() -> None:
    twenty_minutes_s = 1200

    interval = interval_for(twenty_minutes_s * 1000)

    # The fixed cadence would spend the budget partway in and flash mid-track.
    assert interval > 30
    assert twenty_minutes_s / interval <= POLICY.max_partials


def test_ticks_re_pace_around_partials_already_spent() -> None:
    twenty_minutes_ms = 1_200_000

    unspent = interval_for(twenty_minutes_ms)
    nearly_spent = interval_for(twenty_minutes_ms, partials=POLICY.max_partials - 5)

    assert nearly_spent > unspent
