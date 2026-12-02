from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from now_spinning.idle_slot import IdleSlot
from now_spinning.notify.eink.schedule import (
    Asleep,
    Awake,
    FullRefresh,
    IdleJob,
    PaintJob,
    PanelState,
    PanelTimer,
    PartialRefresh,
    Power,
    RefreshPolicy,
    SkippedRefresh,
    SleepJob,
    Timed,
    bar_advancing,
    bar_interval_s,
)
from now_spinning.notify.eink.screen import (
    BlankScreen,
    CardScreen,
    DistanceScreen,
    Drawable,
    ListeningScreen,
    ReleaseLine,
    Screen,
    StatusKind,
    StatusScreen,
    TrackProgress,
    bar,
)

SIX_MINUTES_MS = 360_000


def card_screen(
    elapsed_ms: int = 90_000, duration_ms: int | None = SIX_MINUTES_MS, **overrides: Any
) -> CardScreen:
    fields: dict[str, Any] = dict(
        title="Gloria's Step",
        artist="Bill Evans",
        release_title="Sunday at the Village Vanguard",
        side="A",
        number="2",
        progress=TrackProgress(elapsed_ms, duration_ms) if duration_ms else None,
        up_next="End of record",
    )
    return CardScreen(**{**fields, **overrides})


POLICY = RefreshPolicy(min_progress_refresh_s=30)
END_OF_SIDE_SCREEN = StatusScreen(StatusKind.END_OF_SIDE)
END_OF_RECORD_SCREEN = StatusScreen(StatusKind.END_OF_RECORD)
SUGGESTION_SCREEN = StatusScreen(
    StatusKind.END_OF_RECORD,
    suggestion_line=ReleaseLine(artist="Chet Baker", title="Sings"),
)
UNIDENTIFIED_SCREEN = StatusScreen(StatusKind.UNIDENTIFIED)
LISTENING_SCREEN = ListeningScreen(
    heading="1 hour of spinning in the past year",
    subheading=None,
    first_day=date(2026, 1, 1),
    minutes=(60,),
)


def showing(
    screen: Drawable, at: float = 0.0, *, power: Power | None = None, **fields: Any
) -> PanelState:
    return PanelState(painted=Timed(screen, at), power=power or Awake(at), **fields)


NEEDLE_DOWN_SCREEN = StatusScreen(StatusKind.NEEDLE_DOWN)
ROTATING_EVERY_300_S = replace(POLICY, idle_interval_s=300)
DISTANCE_SCREEN = DistanceScreen(heading="1 mile of groove", subheading=None)


@pytest.mark.parametrize(
    "state,screen,refresh",
    [
        (PanelState(), card_screen(), FullRefresh()),
        (showing(card_screen(0)), card_screen(90_000), PartialRefresh()),
        (
            showing(card_screen(90_000)),
            card_screen(90_400),
            SkippedRefresh(),
        ),
        (showing(card_screen(90_000)), card_screen(30_000), FullRefresh()),
        (showing(card_screen()), card_screen(title="Solar"), FullRefresh()),
        (showing(card_screen(0), power=Asleep()), card_screen(90_000), FullRefresh()),
        (
            showing(card_screen(0), partials=POLICY.max_partials),
            card_screen(90_000),
            FullRefresh(),
        ),
        (showing(NEEDLE_DOWN_SCREEN), card_screen(), FullRefresh()),
        (showing(card_screen()), NEEDLE_DOWN_SCREEN, FullRefresh()),
    ],
    ids=[
        "the first paint is full",
        "the bar only grew: the strip alone",
        "the same pixel on the bar changes nothing",
        "a backward jump flashes",
        "a track change flashes",
        "a sleeping panel lost the base a partial builds on",
        "the ghost-clear cap flashes",
        "a card after a status flashes",
        "a status after a card flashes",
    ],
)
def test_the_refresh_a_screen_gets(
    state: PanelState,
    screen: Drawable,
    refresh: FullRefresh | PartialRefresh | SkippedRefresh,
) -> None:
    assert refresh_for(state, screen) == refresh


def test_a_forced_paint_is_full_even_where_nothing_changed() -> None:
    state = showing(card_screen())

    assert refresh_for(state, card_screen(), force=True) == FullRefresh()


@pytest.mark.parametrize(
    "standing_screen,standing_s",
    [
        (END_OF_SIDE_SCREEN, POLICY.end_of_side_standing_s),
        (END_OF_RECORD_SCREEN, POLICY.end_of_side_standing_s),
        (SUGGESTION_SCREEN, POLICY.idle_interval_s),
    ],
    ids=["end of side", "end of record", "end of record with a suggestion"],
)
def test_a_standing_screen_stands_until_its_standing_time_elapses(
    standing_screen: StatusScreen, standing_s: float
) -> None:
    state = showing(standing_screen, at=100.0)

    assert state.standing(100.0 + standing_s - 1, POLICY)
    assert not state.standing(100.0 + standing_s, POLICY)
    assert state.standing_until(POLICY) == 100.0 + standing_s


def test_a_standing_screen_is_replaced_at_once_by_another_screen() -> None:
    state = showing(END_OF_SIDE_SCREEN, at=100.0)

    assert refresh_for(state, NEEDLE_DOWN_SCREEN, now=101.0) == FullRefresh()


def test_a_status_that_reports_a_state_does_not_stand() -> None:
    state = showing(NEEDLE_DOWN_SCREEN)

    assert state.standing_until(POLICY) is None


def test_a_paint_counts_partials_until_a_full_one_clears_them() -> None:
    state = PanelState()

    in_part_state = state.after_paint(card_screen(0), 1.0, in_part=True).after_paint(
        card_screen(30_000), 2.0, in_part=True
    )
    flashed_state = in_part_state.after_paint(card_screen(60_000), 3.0, in_part=False)

    assert in_part_state.partials == 2
    assert flashed_state.partials == 0


def test_a_paint_wakes_the_panel_and_supersedes_what_was_held_back() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, power=Asleep()).holding(
        UNIDENTIFIED_SCREEN, 5.0
    )

    painted_state = state.after_paint(card_screen(), 10.0, in_part=False)

    assert painted_state.showing == card_screen()
    assert painted_state.held is None
    assert painted_state.power == Awake(10.0)


def test_a_screen_that_changed_nothing_still_supersedes_the_held_screen() -> None:
    state = showing(card_screen()).holding(UNIDENTIFIED_SCREEN, 5.0)
    refresh = refresh_for(state, card_screen())
    assert isinstance(refresh, SkippedRefresh)

    assert state.after_skip().held is None


def refresh_for(
    state: PanelState, screen: Drawable, now: float = 0.0, *, force: bool = False
) -> FullRefresh | PartialRefresh | SkippedRefresh:
    return state.refresh_for(
        screen,
        now,
        force=force,
        bar_px=BAR_PX,
        policy=POLICY,
    )


BAR_PX = 400


def test_a_new_second_that_fills_no_new_pixel_changes_nothing() -> None:
    state = showing(card_screen(90_000))

    refresh = state.refresh_for(
        card_screen(91_000),
        0.0,
        force=False,
        bar_px=100,
        policy=POLICY,
    )

    assert refresh == SkippedRefresh()


@pytest.mark.parametrize(
    "drawn_screen,completed_card_screen",
    [
        (card_screen(355_000), card_screen(SIX_MINUTES_MS)),
        (card_screen(180_000), None),
        (card_screen(SIX_MINUTES_MS), None),
        (card_screen(duration_ms=None), None),
        (NEEDLE_DOWN_SCREEN, None),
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
    drawn_screen: Drawable, completed_card_screen: CardScreen | None
) -> None:
    assert showing(drawn_screen).bar_completion() == completed_card_screen


def test_a_blank_panel_that_slept_waits_for_an_event_alone() -> None:
    assert timers(PanelState(power=Asleep())) == []


def test_a_static_screen_sleeps_a_grace_after_it_was_painted() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, at=100.0)

    assert timers(state) == [PanelTimer(100.0 + POLICY.sleep_grace_s, SleepJob())]


def test_a_sleeping_panel_repaints_what_it_holds_against_burn_in() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, at=100.0, power=Asleep())

    assert timers(state) == [
        PanelTimer(
            100.0 + POLICY.anti_burn_in_s,
            PaintJob(NEEDLE_DOWN_SCREEN, cause="anti_burn_in", force=True),
        )
    ]


def test_a_sleeping_blank_panel_is_never_repainted() -> None:
    state = showing(BlankScreen(), at=100.0, power=Asleep())

    assert timers(state) == []


@pytest.mark.parametrize(
    "held_status_screen,grace_s",
    [
        (UNIDENTIFIED_SCREEN, POLICY.unidentified_grace_s),
        (END_OF_SIDE_SCREEN, POLICY.side_ending_grace_s),
    ],
    ids=["an unidentified track", "a side ending"],
)
def test_a_held_screen_is_painted_on_its_own_grace(
    held_status_screen: StatusScreen, grace_s: float
) -> None:
    state = showing(card_screen()).holding(held_status_screen, 50.0)

    assert timers(state)[0] == PanelTimer(
        50.0 + grace_s, PaintJob(held_status_screen, cause="grace")
    )


@pytest.mark.parametrize(
    "screen,standing_s",
    [
        (END_OF_SIDE_SCREEN, POLICY.end_of_side_standing_s),
        (SUGGESTION_SCREEN, POLICY.idle_interval_s),
        (LISTENING_SCREEN, POLICY.idle_interval_s),
    ],
    ids=["end of side", "end of record with a suggestion", "an idle screen"],
)
def test_the_idle_rotation_moves_on_when_a_screen_has_stood_its_time(
    screen: Drawable, standing_s: float
) -> None:
    state = showing(screen, at=100.0)

    assert timers(state)[0] == PanelTimer(100.0 + standing_s, IdleJob())


@pytest.mark.parametrize("screen", [card_screen(), NEEDLE_DOWN_SCREEN, BlankScreen()])
def test_the_idle_rotation_leaves_any_other_screen_alone(screen: Drawable) -> None:
    state = showing(screen, at=100.0)

    assert not any(isinstance(timer.job, IdleJob) for timer in timers(state))


def test_the_idle_rotation_stands_still_until_the_night_ends() -> None:
    state = showing(LISTENING_SCREEN, at=100.0).idle_resuming_at(50_000.0)

    assert timers(state)[0] == PanelTimer(50_000.0, IdleJob())


def test_a_night_ending_before_the_screen_has_stood_its_time_moves_nothing() -> None:
    state = showing(LISTENING_SCREEN, at=100.0).idle_resuming_at(200.0)

    assert timers(state)[0] == PanelTimer(100.0 + POLICY.idle_interval_s, IdleJob())


def test_a_paint_ends_the_night_for_the_idle_rotation() -> None:
    state = (
        showing(LISTENING_SCREEN, at=100.0)
        .idle_resuming_at(50_000.0)
        .after_paint(LISTENING_SCREEN, 300.0, in_part=False)
    )

    assert timers(state)[0] == PanelTimer(300.0 + POLICY.idle_interval_s, IdleJob())


def test_the_idle_rotation_waits_out_a_failed_paint() -> None:
    state = showing(LISTENING_SCREEN, at=100.0).after_failure(
        100.0 + POLICY.idle_interval_s
    )

    assert timers(state)[0] == PanelTimer(
        100.0 + POLICY.idle_interval_s + POLICY.retry_after_failure_s, IdleJob()
    )


def test_timers_take_precedence_in_a_fixed_order() -> None:
    state = (
        showing(card_screen(0), at=0.0)
        .arrived(card_screen(0), 0.0)
        .holding(END_OF_SIDE_SCREEN, 0.0)
        .after_paint(SUGGESTION_SCREEN, 0.0, in_part=False)
        .holding(END_OF_SIDE_SCREEN, 0.0)
    )

    assert [type(timer.job) for timer in timers(state)] == [
        PaintJob,
        IdleJob,
        PaintJob,
        SleepJob,
    ]
    assert [
        timer.job.cause for timer in timers(state) if isinstance(timer.job, PaintJob)
    ] == [
        "grace",
        "tick",
    ]


def test_the_due_timer_is_the_first_in_precedence_whose_moment_has_come() -> None:
    state = showing(END_OF_SIDE_SCREEN, at=0.0).holding(UNIDENTIFIED_SCREEN, 0.0)
    grace_s = POLICY.unidentified_grace_s

    before_timer = state.due(grace_s - 1, policy=POLICY)
    due_timer = state.due(grace_s, policy=POLICY)

    assert before_timer is None
    assert due_timer is not None and due_timer.job == PaintJob(
        UNIDENTIFIED_SCREEN, cause="grace"
    )


def test_the_bar_ticks_an_interval_after_it_arrived_with_the_bar_as_it_will_stand() -> (
    None
):
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 100.0)
        .after_paint(arrived_card_screen, 100.0, in_part=False)
    )
    interval = bar_interval_s(
        policy=POLICY,
        showing=arrived_card_screen,
        elapsed_s=0,
        partials=0,
    )

    [tick_timer, _sleep] = timers(state, now=100.0)

    assert tick_timer.at == 100.0 + interval
    assert ticked_to_ms(tick_timer) == int(interval * 1000)


def test_a_turn_that_comes_late_ticks_the_bar_to_where_it_is_now() -> None:
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 100.0)
        .after_paint(arrived_card_screen, 100.0, in_part=False)
    )

    [tick_timer, _sleep] = timers(state, now=200.0)

    assert ticked_to_ms(tick_timer) == 100_000


def ticked_to_ms(timer: PanelTimer) -> int:
    assert isinstance(timer.job, PaintJob) and timer.job.ticks
    progress = bar(timer.job.screen)
    assert progress is not None
    return progress.elapsed_ms


def test_a_tick_that_drew_nothing_still_moves_the_cadence_on() -> None:
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 100.0)
        .after_paint(arrived_card_screen, 100.0, in_part=False)
    )
    [first_timer, _] = timers(state, now=100.0)

    [next_timer, _] = timers(state.ticked(first_timer.at), now=first_timer.at)

    assert next_timer.at > first_timer.at


def test_a_bar_painted_full_has_no_tick_so_the_panel_can_sleep() -> None:
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 0.0)
        .after_paint(card_screen(SIX_MINUTES_MS), 0.0, in_part=True)
    )

    assert [type(timer.job) for timer in timers(state)] == [SleepJob]


def test_a_bar_switched_off_never_ticks() -> None:
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 0.0)
        .after_paint(arrived_card_screen, 0.0, in_part=False)
    )

    assert [
        type(timer.job)
        for timer in state.timers(0.0, policy=RefreshPolicy(min_progress_refresh_s=0))
    ] == [SleepJob]


@pytest.mark.parametrize(
    "showing,policy,advancing",
    [
        (card_screen(), POLICY, True),
        (BlankScreen(), POLICY, False),
        (card_screen(duration_ms=None), POLICY, False),
        (card_screen(), RefreshPolicy(min_progress_refresh_s=0), False),
    ],
    ids=["a bar", "no bar", "no running time", "disabled"],
)
def test_the_bar_advances_only_on_a_screen_that_has_one(
    showing: Screen, policy: RefreshPolicy, advancing: bool
) -> None:
    assert bar_advancing(policy=policy, showing=showing, painted=None) is advancing


def test_a_bar_painted_full_stops_ticking_so_the_panel_can_sleep() -> None:
    playing_card_screen = card_screen(0, 200_000)
    halfway_card_screen = card_screen(100_000, 200_000)
    at_the_end_card_screen = card_screen(200_000, 200_000)

    assert bar_advancing(
        policy=POLICY, showing=playing_card_screen, painted=halfway_card_screen
    )
    assert not bar_advancing(
        policy=POLICY, showing=playing_card_screen, painted=at_the_end_card_screen
    )


def test_a_track_that_fits_the_partial_budget_keeps_the_configured_cadence() -> None:
    assert interval_for(SIX_MINUTES_MS) == 30


def test_a_long_track_stretches_its_ticks_to_fit_the_partial_budget() -> None:
    twenty_minutes_s = 1200

    interval = interval_for(twenty_minutes_s * 1000)

    assert interval > 30
    assert twenty_minutes_s / interval <= POLICY.max_partials


def test_ticks_re_pace_around_partials_already_spent() -> None:
    twenty_minutes_ms = 1_200_000

    unspent = interval_for(twenty_minutes_ms)
    nearly_spent = interval_for(twenty_minutes_ms, partials=POLICY.max_partials - 5)

    assert nearly_spent > unspent


def interval_for(duration_ms: int, *, partials: int = 0) -> float:
    return bar_interval_s(
        policy=POLICY,
        showing=card_screen(0, duration_ms),
        elapsed_s=0.0,
        partials=partials,
    )


def test_after_a_failed_paint_no_paint_is_due_until_the_retry_interval() -> None:
    grace_s = POLICY.unidentified_grace_s
    state = (
        showing(card_screen()).holding(UNIDENTIFIED_SCREEN, 0.0).after_failure(grace_s)
    )

    at_once = state.due(grace_s, policy=POLICY)
    retried = state.due(grace_s + POLICY.retry_after_failure_s, policy=POLICY)

    assert at_once is None
    assert retried is not None and retried.job == PaintJob(
        UNIDENTIFIED_SCREEN, cause="grace"
    )


def test_a_failed_paint_leaves_the_sleep_where_it_was() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, at=100.0).after_failure(150.0)

    assert PanelTimer(100.0 + POLICY.sleep_grace_s, SleepJob()) in timers(state)


def test_a_paint_that_failed_on_a_sleeping_panel_sleeps_it_after_the_grace() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, at=100.0, power=Asleep()).after_failure(200.0)

    assert PanelTimer(200.0 + POLICY.sleep_grace_s, SleepJob()) in timers(state)


def test_a_panel_failing_from_sleep_sleeps_though_every_retry_fails() -> None:
    state = showing(NEEDLE_DOWN_SCREEN, at=100.0, power=Asleep()).after_failure(200.0)
    retried_at = 200.0 + POLICY.retry_after_failure_s

    assert PanelTimer(200.0 + POLICY.sleep_grace_s, SleepJob()) in timers(
        state.after_failure(retried_at)
    )


def test_a_bar_slower_than_the_sleep_grace_ticks_before_the_panel_sleeps() -> None:
    arrived_card_screen = card_screen(0)
    state = (
        PanelState()
        .arrived(arrived_card_screen, 0.0)
        .after_paint(arrived_card_screen, 0.0, in_part=False)
    )
    policy = RefreshPolicy(min_progress_refresh_s=POLICY.sleep_grace_s * 2)

    timer = state.due(policy.sleep_grace_s, policy=policy)

    assert timer is not None
    assert isinstance(timer.job, PaintJob) and timer.job.ticks


def timers(state: PanelState, now: float = 0.0) -> list[PanelTimer]:
    return state.timers(now, policy=POLICY)


def test_a_paint_that_succeeded_ends_the_failure_streak() -> None:
    state = showing(NEEDLE_DOWN_SCREEN).after_failure(10.0)

    assert state.failing
    assert not state.after_paint(NEEDLE_DOWN_SCREEN, 70.0, in_part=False).failing


@pytest.mark.parametrize(
    "screen,slot",
    [
        (LISTENING_SCREEN, IdleSlot.DISTANCE),
        (END_OF_SIDE_SCREEN, IdleSlot.LISTENING),
        (SUGGESTION_SCREEN, IdleSlot.LISTENING),
        (card_screen(), IdleSlot.LISTENING),
    ],
    ids=["idle", "end of side", "end of record with a suggestion", "card"],
)
def test_the_rotation_goes_on_after_the_idle_screen_showing_or_from_its_start(
    screen: Drawable, slot: IdleSlot
) -> None:
    assert showing(screen).first_slot(POLICY) == slot


def test_nothing_painted_starts_the_rotation_from_its_start() -> None:
    assert PanelState().first_slot(POLICY) == IdleSlot.LISTENING


@pytest.mark.parametrize(
    "stood_s,slot",
    [(149.0, IdleSlot.LISTENING), (150.0, IdleSlot.DISTANCE)],
    ids=["cut short", "seen"],
)
def test_a_record_returns_the_rotation_to_the_screen_it_interrupted(
    stood_s: float, slot: IdleSlot
) -> None:
    state = showing(LISTENING_SCREEN).after_paint(
        NEEDLE_DOWN_SCREEN, stood_s, in_part=False
    )

    assert state.first_slot(ROTATING_EVERY_300_S) == slot


def test_the_screens_of_a_record_keep_the_screen_it_interrupted() -> None:
    state = (
        showing(LISTENING_SCREEN)
        .after_paint(NEEDLE_DOWN_SCREEN, 100.0, in_part=False)
        .after_paint(card_screen(), 200.0, in_part=False)
        .after_paint(END_OF_SIDE_SCREEN, 2000.0, in_part=False)
    )

    assert state.first_slot(ROTATING_EVERY_300_S) == IdleSlot.LISTENING


def test_an_idle_screen_painted_forgets_the_screen_interrupted() -> None:
    state = (
        showing(LISTENING_SCREEN)
        .after_paint(NEEDLE_DOWN_SCREEN, 100.0, in_part=False)
        .after_paint(DISTANCE_SCREEN, 200.0, in_part=False)
        .after_paint(NEEDLE_DOWN_SCREEN, 300.0, in_part=False)
    )

    assert state.interrupted is not None
    assert state.interrupted.slot is IdleSlot.DISTANCE
