from datetime import UTC, datetime, timedelta, timezone, tzinfo

from now_spinning.collection.release import Release
from now_spinning.facts import FactContext
from now_spinning.facts.history import (
    longest_gap,
    milestone,
    most_played,
    play_count,
    return_after_a_gap,
    tenure,
    time_of_day,
)
from now_spinning.history import History, ReleasePlays
from tests.facts.releases import release

BEGAN = datetime(2024, 3, 1, tzinfo=UTC)


def at(days: int, hour: int = 20) -> datetime:
    return BEGAN + timedelta(days=days, hours=hour)


def watched(*, began: datetime | None = BEGAN, **records: ReleasePlays) -> History:
    return History(
        began_at=began,
        records={int(name.lstrip("r")): played for name, played in records.items()},
    )


def seen(
    here: Release,
    side: str,
    history: History,
    *,
    now: datetime | None = None,
    zone: tzinfo | None = None,
) -> FactContext:
    return FactContext(
        here,
        side,
        plays=history.records,
        began_at=history.began_at,
        now=now,
        zone=zone,
    )


def test_a_play_count_names_the_window_it_was_counted_over() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(30), at(60))))

    said = play_count(seen(release(1), "A", history))

    assert said == "ReleasePlays 3 times since March 2024"


def test_an_archive_younger_than_a_month_names_the_day_it_began() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(4), at(8))))

    said = play_count(seen(release(1), "A", history, now=at(9)))

    assert said == "ReleasePlays 3 times since 1 March"


def test_an_archive_older_than_a_month_names_the_month() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(30), at(60))))

    said = play_count(seen(release(1), "A", history, now=at(61)))

    assert said == "ReleasePlays 3 times since March 2024"


def test_a_record_the_archive_barely_saw_is_not_counted() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(30))))

    assert play_count(seen(release(1), "A", history)) is None


def test_a_history_that_began_nowhere_names_no_window_and_no_count() -> None:
    history = watched(began=None, r1=ReleasePlays(at=(at(0), at(30), at(60))))

    assert play_count(seen(release(1), "A", history)) is None


def test_a_return_after_months_is_measured_between_two_watched_plays() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(420))))

    said = return_after_a_gap(seen(release(1), "A", history))

    assert said == "First time in 13 months"


def test_a_return_after_ninety_days_is_a_return_after_two_months() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(90))))

    assert return_after_a_gap(seen(release(1), "A", history)) == (
        "First time in 2 months"
    )


def test_a_record_played_last_week_has_not_been_away() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(7))))

    assert return_after_a_gap(seen(release(1), "A", history)) is None


def test_the_longest_gap_is_named_only_when_this_gap_is_it() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(100), at(500))))

    said = longest_gap(seen(release(1), "A", history))

    assert said == "The longest this has sat unplayed since March 2024"


def test_a_gap_shorter_than_an_earlier_one_is_not_the_longest() -> None:
    history = watched(r1=ReleasePlays(at=(at(0), at(400), at(500))))

    assert longest_gap(seen(release(1), "A", history)) is None


def test_a_record_played_mostly_in_the_morning_says_so_of_its_recorded_plays() -> None:
    mornings = tuple(at(day, hour=8) for day in range(4))
    history = watched(r1=ReleasePlays(at=(*mornings, at(9, hour=21))))

    said = time_of_day(seen(release(1), "A", history))

    assert said == "4 of its 5 recorded plays started before noon"


def test_noon_is_the_listeners_and_not_the_one_the_history_stamps_with() -> None:
    evenings = tuple(at(day, hour=1) for day in range(4))
    history = watched(r1=ReleasePlays(at=evenings))
    here = timezone(timedelta(hours=-5))

    said = time_of_day(seen(release(1), "A", history, zone=here))

    assert said == "4 of its 4 recorded plays started after noon"


def test_a_record_played_at_all_hours_says_nothing_about_the_clock() -> None:
    spread = (at(0, hour=8), at(1, hour=9), at(2, hour=20), at(3, hour=21))
    history = watched(r1=ReleasePlays(at=spread))

    assert time_of_day(seen(release(1), "A", history)) is None


def test_the_record_played_most_in_the_window_is_named() -> None:
    history = watched(
        r1=ReleasePlays(at=(at(0), at(1), at(2), at(3))),
        r2=ReleasePlays(at=(at(4), at(5))),
    )

    said = most_played(seen(release(1), "A", history))

    assert said == "Your most played record since March 2024"


def test_a_record_tied_for_most_played_is_not_the_most_played() -> None:
    history = watched(
        r1=ReleasePlays(at=(at(0), at(1), at(2))),
        r2=ReleasePlays(at=(at(3), at(4), at(5))),
    )

    assert most_played(seen(release(1), "A", history)) is None


def sides(count: int) -> ReleasePlays:
    moments = tuple(at(day) for day in range(count))
    return ReleasePlays(at=moments, sides={"A": moments})


def test_a_round_number_of_sides_is_a_milestone() -> None:
    history = watched(r1=sides(10))

    said = milestone(seen(release(1), "A", history))

    assert said == "The 10th side this turntable has played"


def test_a_count_between_milestones_is_not_one() -> None:
    history = watched(r1=sides(11))

    assert milestone(seen(release(1), "A", history)) is None


def test_a_milestone_counts_sides_rather_than_plays() -> None:
    played = ReleasePlays(
        at=(at(0), at(1)), sides={"A": (at(0), at(1)), "B": (at(0), at(1))}
    )
    history = watched(r1=played, r2=sides(6))

    said = milestone(seen(release(1), "A", history))

    assert said == "The 10th side this turntable has played"


def test_owning_it_and_playing_it_are_two_windows_with_two_dates() -> None:
    here = release(1, added="2019-03-04T12:00:00+00:00")
    history = watched(r1=ReleasePlays(at=(at(0), at(30))))

    said = tenure(seen(here, "A", history))

    assert said == "On the shelf since March 2019. ReleasePlays twice since March 2024"


def test_a_record_bought_after_the_archive_started_says_nothing_of_tenure() -> None:
    here = release(1, added="2024-06-01T12:00:00+00:00")
    history = watched(r1=ReleasePlays(at=(at(0), at(30))))

    assert tenure(seen(here, "A", history)) is None


def test_the_sides_played_so_far_tonight_are_not_counted() -> None:
    history = watched(
        r1=ReleasePlays(at=(at(0), at(30), at(60)), last_ended_at=at(60, hour=21))
    )

    said = play_count(seen(release(1), "A", history, now=at(60, hour=21)))

    assert said is None


def test_a_record_the_archive_first_saw_tonight_has_no_count() -> None:
    history = watched(r1=ReleasePlays(at=(at(60),), last_ended_at=at(60, hour=21)))

    said = tenure(
        seen(
            release(1, added="2019-03-04T12:00:00+00:00"),
            "A",
            history,
            now=at(60, hour=21),
        )
    )

    assert said is None
