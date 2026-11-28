from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

import pytest

from now_spinning.collection.release import Release
from now_spinning.facts import FactContext
from now_spinning.facts.history import (
    longest_wait,
    milestone,
    most_played,
    play_count,
    return_after_a_wait,
    tenure,
    time_of_day,
)
from now_spinning.history import History, ReleasePlays
from tests.facts.contexts import BEGAN, LONG_AFTER, fact_context
from tests.facts.releases import release


def test_a_play_count_names_the_window_it_was_counted_over() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30), at(60))))

    text = play_count(context_in_window(release(1), "A", history))

    assert text == "Played 3 times since March 2024"


def test_the_window_opens_in_the_listener_s_month() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30), at(60))))

    text = play_count(context_in_window(release(1), "A", history, zone=WEST_OF_UTC))

    assert text == "Played 3 times since February 2024"


def test_a_history_younger_than_a_month_names_the_day_it_began() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(4), at(8))))

    text = play_count(context_in_window(release(1), "A", history, now=at(9)))

    assert text == "Played 3 times since 1 March"


def test_a_history_older_than_a_month_names_the_month() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30), at(60))))

    text = play_count(context_in_window(release(1), "A", history, now=at(61)))

    assert text == "Played 3 times since March 2024"


def test_a_record_the_history_barely_saw_is_not_counted() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30))))

    assert play_count(context_in_window(release(1), "A", history)) is None


def test_a_history_that_began_nowhere_names_no_window_and_no_count() -> None:
    history = history_in_window(began=None, r1=ReleasePlays(at=(at(0), at(30), at(60))))

    assert play_count(context_in_window(release(1), "A", history)) is None


def test_a_return_after_months_is_measured_from_the_last_play_to_tonight() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0),)))

    text = return_after_a_wait(context_in_window(release(1), "A", history, now=at(420)))

    assert text == "Back on after 13 months; last played March 2024"


def test_the_last_play_is_dated_in_the_listener_s_month() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(datetime(2024, 4, 1, 2, tzinfo=UTC),))
    )

    text = return_after_a_wait(
        context_in_window(release(1), "A", history, now=at(420), zone=WEST_OF_UTC)
    )

    assert text == "Back on after 12 months; last played March 2024"


@pytest.mark.parametrize(
    ("days", "text"),
    [
        (91, None),
        (92, "Back on after 3 months; last played March 2024"),
    ],
)
def test_a_return_is_told_from_three_months_on(days: int, text: str | None) -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0),)))

    returned = return_after_a_wait(
        context_in_window(release(1), "A", history, now=at(days))
    )

    assert returned == text


def test_a_record_played_last_week_has_not_been_away() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0),)))

    assert (
        return_after_a_wait(context_in_window(release(1), "A", history, now=at(7)))
        is None
    )


def test_the_sides_played_earlier_tonight_are_not_the_last_play() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(at(0), at(420)), last_ended_at=at(420, hour=21))
    )

    text = return_after_a_wait(
        context_in_window(release(1), "A", history, now=at(420, hour=21))
    )

    assert text == "Back on after 13 months; last played March 2024"


def test_the_longest_wait_is_named_only_when_the_wait_just_closed_is_it() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(100))))

    text = longest_wait(context_in_window(release(1), "A", history, now=at(500)))

    assert text == "Its longest wait between plays since March 2024"


def test_a_wait_shorter_than_an_earlier_one_is_not_the_longest() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(400))))

    assert (
        longest_wait(context_in_window(release(1), "A", history, now=at(500))) is None
    )


def test_a_wait_as_long_as_an_earlier_one_is_not_the_longest() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(120))))

    assert (
        longest_wait(context_in_window(release(1), "A", history, now=at(240))) is None
    )


def test_a_wait_is_measured_to_tonight_rather_than_between_past_plays() -> None:
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(400))))

    assert (
        longest_wait(context_in_window(release(1), "A", history, now=at(407))) is None
    )


def test_a_record_played_mostly_in_the_morning_says_so_of_its_recorded_plays() -> None:
    mornings = tuple(at(day, hour=8) for day in range(4))
    history = history_in_window(r1=ReleasePlays(at=(*mornings, at(9, hour=21))))

    text = time_of_day(context_in_window(release(1), "A", history))

    assert text == "4 of its 5 plays since March 2024 started before noon"


def test_noon_is_the_listeners_and_not_the_one_the_history_stamps_with() -> None:
    evenings = tuple(at(day, hour=1) for day in range(4))
    history = history_in_window(r1=ReleasePlays(at=evenings))

    text = time_of_day(context_in_window(release(1), "A", history, zone=WEST_OF_UTC))

    assert text == "4 of its 4 plays since February 2024 started after noon"


def test_each_play_is_read_by_the_offset_in_force_when_it_played() -> None:
    winter_mornings = tuple(
        datetime(2026, 1, day, 16, 30, tzinfo=UTC) for day in range(5, 9)
    )
    history = history_in_window(
        began=datetime(2025, 12, 1, tzinfo=UTC), r1=ReleasePlays(at=winter_mornings)
    )

    text = time_of_day(
        context_in_window(
            release(1),
            "A",
            history,
            now=datetime(2026, 7, 1, 16, 30, tzinfo=UTC),
            zone=NEW_YORK,
        )
    )

    assert text == "4 of its 4 plays since November 2025 started before noon"


NEW_YORK = ZoneInfo("America/New_York")


def test_a_record_played_at_all_hours_says_nothing_about_the_clock() -> None:
    spread = (at(0, hour=8), at(1, hour=9), at(2, hour=20), at(3, hour=21))
    history = history_in_window(r1=ReleasePlays(at=spread))

    assert time_of_day(context_in_window(release(1), "A", history)) is None


def test_the_record_played_most_in_the_window_is_named() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(at(0), at(1), at(2), at(3))),
        r2=ReleasePlays(at=(at(4), at(5))),
    )

    text = most_played(context_in_window(release(1), "A", history))

    assert text == "Your most played record since March 2024"


def test_a_record_tied_for_most_played_is_not_the_most_played() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(at(0), at(1), at(2))),
        r2=ReleasePlays(at=(at(3), at(4), at(5))),
    )

    assert most_played(context_in_window(release(1), "A", history)) is None


def test_the_side_that_just_ended_makes_a_round_number_a_milestone() -> None:
    history = history_in_window(r1=sides(9))

    text = milestone(context_in_window(release(1), "A", history))

    assert text == "The 10th side on the turntable since March 2024"


def test_a_count_between_milestones_is_not_one() -> None:
    history = history_in_window(r1=sides(10))

    assert milestone(context_in_window(release(1), "A", history)) is None


def test_a_milestone_counts_sides_rather_than_plays() -> None:
    release_plays = ReleasePlays(
        at=(at(0), at(1)), sides={"A": (at(0), at(1)), "B": (at(0), at(1))}
    )
    history = history_in_window(r1=release_plays, r2=sides(5))

    text = milestone(context_in_window(release(1), "A", history))

    assert text == "The 10th side on the turntable since March 2024"


def sides(count: int) -> ReleasePlays:
    moments = tuple(at(day) for day in range(count))
    return ReleasePlays(at=moments, sides={"A": moments})


def test_owning_it_and_playing_it_are_two_windows_with_two_dates() -> None:
    this_release = release(1, added="2019-03-04T12:00:00+00:00")
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30))))

    text = tenure(context_in_window(this_release, "A", history))

    assert text == "In the collection since March 2019. Played twice since March 2024"


def test_a_record_bought_after_the_history_started_says_nothing_of_tenure() -> None:
    this_release = release(1, added="2024-06-01T12:00:00+00:00")
    history = history_in_window(r1=ReleasePlays(at=(at(0), at(30))))

    assert tenure(context_in_window(this_release, "A", history)) is None


def test_the_sides_played_so_far_tonight_are_not_counted() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(at(0), at(30), at(60)), last_ended_at=at(60, hour=21))
    )

    text = play_count(context_in_window(release(1), "A", history, now=at(60, hour=21)))

    assert text is None


def test_a_side_joins_tonight_s_play_by_when_it_went_on() -> None:
    history = history_in_window(
        r1=ReleasePlays(
            at=(at(0), at(30), at(60)),
            last_ended_at=at(60) + timedelta(minutes=20),
        )
    )
    side_started_at = at(60, hour=21) + timedelta(minutes=15)

    text = play_count(
        context_in_window(
            release(1),
            "B",
            history,
            now=side_started_at + timedelta(minutes=25),
            side_started_at=side_started_at,
        )
    )

    assert text is None


def test_a_record_the_history_first_saw_tonight_has_no_count() -> None:
    history = history_in_window(
        r1=ReleasePlays(at=(at(60),), last_ended_at=at(60, hour=21))
    )

    text = tenure(
        context_in_window(
            release(1, added="2019-03-04T12:00:00+00:00"),
            "A",
            history,
            now=at(60, hour=21),
        )
    )

    assert text is None


WEST_OF_UTC = timezone(timedelta(hours=-5))


def history_in_window(
    *, began: datetime | None = BEGAN, **release_plays_by_name: ReleasePlays
) -> History:
    return History(
        began_at=began,
        plays={
            int(name.lstrip("r")): release_plays
            for name, release_plays in release_plays_by_name.items()
        },
    )


def at(days: int, hour: int = 20) -> datetime:
    return BEGAN + timedelta(days=days, hours=hour)


def context_in_window(
    this_release: Release,
    side: str,
    history: History,
    *,
    now: datetime | None = None,
    side_started_at: datetime | None = None,
    zone: tzinfo = UTC,
) -> FactContext:
    return fact_context(
        this_release,
        side,
        history=history,
        now=LONG_AFTER if now is None else now,
        side_started_at=side_started_at,
        zone=zone,
    )
