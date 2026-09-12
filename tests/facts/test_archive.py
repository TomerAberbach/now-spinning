"""Facts from the listening history, and the claims they refuse to make."""

from datetime import UTC, datetime, timedelta, timezone, tzinfo

from now_spinning.collection.release import Release
from now_spinning.facts import Context
from now_spinning.facts.archive import (
    longest_gap,
    milestone,
    most_played,
    play_count,
    return_after_a_gap,
    tenure,
    time_of_day,
)
from now_spinning.history import History, Played
from tests.facts.shelf import release

BEGAN = datetime(2024, 3, 1, tzinfo=UTC)


def at(days: int, hour: int = 20) -> datetime:
    return BEGAN + timedelta(days=days, hours=hour)


def watched(*, began: datetime | None = BEGAN, **records: Played) -> History:
    """A history that began when it says and saw what it says.

    Keyword names are release ids, since a test reads better naming the
    record than building a line.
    """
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
) -> Context:
    """A side ending on ``here``, with what the archive has watched."""
    return Context(
        here,
        side,
        plays=history.records,
        began_at=history.began_at,
        now=now,
        zone=zone,
    )


# -- how often, and over what window --------------------------------------------


def test_a_play_count_names_the_window_it_was_counted_over() -> None:
    """A count with no window reads as a lifetime total, and the archive
    knows nothing about before it started watching."""
    history = watched(r1=Played(at=(at(0), at(30), at(60))))

    said = play_count(seen(release(1), "A", history))

    assert said == "Played 3 times since March 2024"


def test_an_archive_younger_than_a_month_names_the_day_it_began() -> None:
    """A month name reads as the whole month, so an archive nine days old
    that named one would claim three weeks nobody was watching."""
    history = watched(r1=Played(at=(at(0), at(4), at(8))))

    said = play_count(seen(release(1), "A", history, now=at(9)))

    assert said == "Played 3 times since 1 March"


def test_an_archive_older_than_a_month_names_the_month() -> None:
    history = watched(r1=Played(at=(at(0), at(30), at(60))))

    said = play_count(seen(release(1), "A", history, now=at(61)))

    assert said == "Played 3 times since March 2024"


def test_a_record_the_archive_barely_saw_is_not_counted() -> None:
    history = watched(r1=Played(at=(at(0), at(30))))

    assert play_count(seen(release(1), "A", history)) is None


def test_a_history_that_began_nowhere_names_no_window_and_no_count() -> None:
    history = watched(began=None, r1=Played(at=(at(0), at(30), at(60))))

    assert play_count(seen(release(1), "A", history)) is None


# -- how long it has been -------------------------------------------------------


def test_a_return_after_months_is_measured_between_two_watched_plays() -> None:
    history = watched(r1=Played(at=(at(0), at(420))))

    said = return_after_a_gap(seen(release(1), "A", history))

    assert said == "First time in 13 months"


def test_a_return_after_ninety_days_is_a_return_after_two_months() -> None:
    """The bar is in days, and only the sentence rounds to months."""
    history = watched(r1=Played(at=(at(0), at(90))))

    assert return_after_a_gap(seen(release(1), "A", history)) == (
        "First time in 2 months"
    )


def test_a_record_played_last_week_has_not_been_away() -> None:
    history = watched(r1=Played(at=(at(0), at(7))))

    assert return_after_a_gap(seen(release(1), "A", history)) is None


def test_the_longest_gap_is_named_only_when_this_gap_is_it() -> None:
    history = watched(r1=Played(at=(at(0), at(100), at(500))))

    said = longest_gap(seen(release(1), "A", history))

    assert said == "The longest this has sat unplayed since March 2024"


def test_a_gap_shorter_than_an_earlier_one_is_not_the_longest() -> None:
    history = watched(r1=Played(at=(at(0), at(400), at(500))))

    assert longest_gap(seen(release(1), "A", history)) is None


# -- when in the day ------------------------------------------------------------


def test_a_record_played_mostly_in_the_morning_says_so_of_its_recorded_plays() -> None:
    mornings = tuple(at(day, hour=8) for day in range(4))
    history = watched(r1=Played(at=(*mornings, at(9, hour=21))))

    said = time_of_day(seen(release(1), "A", history))

    assert said == "4 of its 5 recorded plays started before noon"


def test_noon_is_the_listeners_and_not_the_one_the_history_stamps_with() -> None:
    """Four evenings in New York are stamped after midnight in UTC, and
    reading the stamp would call them mornings."""
    evenings = tuple(at(day, hour=1) for day in range(4))
    history = watched(r1=Played(at=evenings))
    here = timezone(timedelta(hours=-5))

    said = time_of_day(seen(release(1), "A", history, zone=here))

    assert said == "4 of its 4 recorded plays started after noon"


def test_a_record_played_at_all_hours_says_nothing_about_the_clock() -> None:
    spread = (at(0, hour=8), at(1, hour=9), at(2, hour=20), at(3, hour=21))
    history = watched(r1=Played(at=spread))

    assert time_of_day(seen(release(1), "A", history)) is None


# -- against the rest of the shelf ----------------------------------------------


def test_the_record_played_most_in_the_window_is_named() -> None:
    history = watched(
        r1=Played(at=(at(0), at(1), at(2), at(3))), r2=Played(at=(at(4), at(5)))
    )

    said = most_played(seen(release(1), "A", history))

    assert said == "Your most played record since March 2024"


def test_a_record_tied_for_most_played_is_not_the_most_played() -> None:
    history = watched(
        r1=Played(at=(at(0), at(1), at(2))), r2=Played(at=(at(3), at(4), at(5)))
    )

    assert most_played(seen(release(1), "A", history)) is None


# -- what the turntable has done ------------------------------------------------


def sides(count: int) -> Played:
    """A record whose sides went on ``count`` times, one play each."""
    moments = tuple(at(day) for day in range(count))
    return Played(at=moments, sides={"A": moments})


def test_a_round_number_of_sides_is_a_milestone() -> None:
    history = watched(r1=sides(10))

    said = milestone(seen(release(1), "A", history))

    assert said == "The 10th side this turntable has played"


def test_a_count_between_milestones_is_not_one() -> None:
    history = watched(r1=sides(11))

    assert milestone(seen(release(1), "A", history)) is None


def test_a_milestone_counts_sides_rather_than_plays() -> None:
    """A record played through is one play of several sides, and this is
    the one shape that counts the sides."""
    played = Played(at=(at(0), at(1)), sides={"A": (at(0), at(1)), "B": (at(0), at(1))})
    history = watched(r1=played, r2=sides(6))

    said = milestone(seen(release(1), "A", history))

    assert said == "The 10th side this turntable has played"


# -- how long it has been owned --------------------------------------------------


def test_owning_it_and_playing_it_are_two_windows_with_two_dates() -> None:
    """One clause would read as a count running back to the purchase, and
    the archive knows nothing about those years."""
    here = release(1, added="2019-03-04T12:00:00+00:00")
    history = watched(r1=Played(at=(at(0), at(30))))

    said = tenure(seen(here, "A", history))

    assert said == "On the shelf since March 2019. Played twice since March 2024"


def test_a_record_bought_after_the_archive_started_says_nothing_of_tenure() -> None:
    here = release(1, added="2024-06-01T12:00:00+00:00")
    history = watched(r1=Played(at=(at(0), at(30))))

    assert tenure(seen(here, "A", history)) is None


# -- the play still going ------------------------------------------------------


def test_the_sides_played_so_far_tonight_are_not_counted() -> None:
    """They are in the archive by the time the side ending is asked about,
    and a count that included them would read the listener their evening."""
    history = watched(
        r1=Played(at=(at(0), at(30), at(60)), last_ended_at=at(60, hour=21))
    )

    said = play_count(seen(release(1), "A", history, now=at(60, hour=21)))

    assert said is None


def test_a_record_the_archive_first_saw_tonight_has_no_count() -> None:
    history = watched(r1=Played(at=(at(60),), last_ended_at=at(60, hour=21)))

    said = tenure(
        seen(
            release(1, added="2019-03-04T12:00:00+00:00"),
            "A",
            history,
            now=at(60, hour=21),
        )
    )

    assert said is None
