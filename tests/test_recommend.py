from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from now_spinning.collection.release import Release
from now_spinning.history import History, ReleasePlays
from now_spinning.history.lines import SuggestionLine
from now_spinning.recommend import Suggestion, rank


def test_the_record_longest_unplayed_comes_first() -> None:
    releases = [release(1), release(2), release(3)]

    suggestions = ranked(
        releases,
        history(
            r1="2026-06-01T20:00:00Z",
            r2="2026-02-01T20:00:00Z",
            r3="2026-04-01T20:00:00Z",
        ),
    )

    assert order(suggestions) == [2, 3, 1]


def test_a_record_the_history_never_saw_comes_before_one_it_did() -> None:
    releases = [release(1), release(2)]

    suggestions = ranked(releases, history(r1="2026-06-01T20:00:00Z"))

    assert order(suggestions) == [2, 1]


def test_a_record_bought_after_a_play_is_not_the_longer_unplayed_one() -> None:
    releases = [release(1, added="2026-07-01T00:00:00+00:00"), release(2)]

    suggestions = ranked(releases, history(r2="2026-03-01T20:00:00Z"))

    assert order(suggestions) == [2, 1]


def test_the_record_just_played_is_not_suggested() -> None:
    just_played_release = release(1)

    suggestions = ranked(
        [just_played_release, release(2)],
        history(),
        just_played_release=just_played_release,
    )

    assert order(suggestions) == [2]


def test_another_pressing_of_the_record_just_played_is_not_suggested() -> None:
    just_played_release = release(1, master_id=7)

    suggestions = ranked(
        [just_played_release, release(2, master_id=7), release(3)],
        history(),
        just_played_release=just_played_release,
    )

    assert order(suggestions) == [3]


def test_a_rare_shared_style_beats_a_common_one() -> None:
    playing_release = release(1, styles=("Neo Soul", "Pop Rock"))
    releases = [
        playing_release,
        release(2, styles=("Pop Rock",)),
        release(3, styles=("Neo Soul",)),
        *[release(i, styles=("Pop Rock",)) for i in range(10, 20)],
    ]

    suggestions = ranked(releases, history(), just_played_release=playing_release)

    assert order(suggestions)[0] == 3


def test_a_shared_genre_ranks_a_record_that_shares_no_style() -> None:
    playing_release = release(1, genres=("Jazz",), styles=("Modal",))
    releases = [
        playing_release,
        release(2, genres=("Jazz",)),
        release(3, genres=("Rock",)),
    ]

    suggestions = ranked(releases, history(), just_played_release=playing_release)

    assert order(suggestions) == [2, 3]


def test_records_played_the_same_day_are_separated_by_what_just_played() -> None:
    playing_release = release(1, genres=("Jazz",))
    releases = [
        playing_release,
        release(2, genres=("Rock",)),
        release(3, genres=("Jazz",)),
    ]

    suggestions = ranked(
        releases,
        history(r2="2026-03-01T14:00:00Z", r3="2026-03-01T17:30:00Z"),
        just_played_release=playing_release,
    )

    assert order(suggestions) == [3, 2]


def test_a_record_played_a_day_earlier_still_comes_first() -> None:
    playing_release = release(1, genres=("Jazz",))
    releases = [
        playing_release,
        release(2, genres=("Rock",)),
        release(3, genres=("Jazz",)),
    ]

    suggestions = ranked(
        releases,
        history(r2="2026-02-28T23:00:00Z", r3="2026-03-01T00:30:00Z"),
        just_played_release=playing_release,
    )

    assert order(suggestions) == [2, 3]


def test_what_the_record_shares_is_reported() -> None:
    playing_release = release(1, genres=("Jazz",), styles=("Modal", "Cool Jazz"))
    other = release(2, genres=("Jazz",), styles=("Modal",))

    (suggestion,) = ranked(
        [playing_release, other],
        history(),
        just_played_release=playing_release,
    )

    assert suggestion.shared == ("Jazz", "Modal")
    assert suggestion.affinity > 0


def test_a_record_sharing_nothing_is_still_suggested() -> None:
    playing_release = release(1, genres=("Jazz",))
    releases = [playing_release, release(2, genres=("Rock",))]

    (suggestion,) = ranked(releases, history(), just_played_release=playing_release)

    assert suggestion.shared == ()
    assert suggestion.affinity == 0


def test_a_better_rated_record_wins_a_tie() -> None:
    releases = [release(1, rating=2), release(2, rating=5)]

    assert order(ranked(releases, history())) == [2, 1]


def test_an_unrated_record_beats_a_middling_one_and_loses_to_a_favourite() -> None:
    releases = [release(1, rating=2), release(2), release(3, rating=5)]

    assert order(ranked(releases, history())) == [3, 2, 1]


def test_the_seed_decides_what_nothing_else_does() -> None:
    releases = [release(i) for i in range(1, 8)]

    monday = order(ranked(releases, history(), seed="2026-08-10"))
    tuesday = order(ranked(releases, history(), seed="2026-08-11"))

    assert monday != tuesday
    assert sorted(monday) == sorted(tuesday)


def test_the_seed_is_the_listener_s_date_unless_given() -> None:
    releases = [release(i) for i in range(1, 8)]
    new_york = ZoneInfo("America/New_York")
    evening_in_new_york = datetime(2026, 8, 11, 1, tzinfo=UTC)

    unseeded = ranked(releases, history(), at=evening_in_new_york, zone=new_york)

    assert order(unseeded) == order(
        ranked(
            releases,
            history(),
            at=evening_in_new_york,
            zone=new_york,
            seed="2026-08-10",
        )
    )


def test_the_same_seed_answers_the_same_way_twice() -> None:
    releases = [release(i) for i in range(1, 8)]

    assert order(ranked(releases, history(), seed="x")) == order(
        ranked(releases, history(), seed="x")
    )


def test_an_empty_collection_suggests_nothing() -> None:
    assert ranked([], history()) == []


def test_a_record_suggested_lately_waits_its_turn() -> None:
    releases = [release(1), release(2)]
    history = History(
        began_at=BEGAN, suggestions=suggestion_lines(r1="2026-08-06T21:00:00Z")
    )

    suggestions = ranked(releases, history, at=NOW, repeat_after=FORTNIGHT)

    assert order(suggestions) == [2, 1]


def test_a_record_suggested_long_ago_is_suggested_again() -> None:
    releases = [release(1), release(2)]
    history = History(
        began_at=BEGAN, suggestions=suggestion_lines(r1="2026-06-01T21:00:00Z")
    )

    suggestions = ranked(releases, history, at=NOW, repeat_after=FORTNIGHT, seed="x")

    assert not suggestions[0].held_back


def test_a_collection_suggested_end_to_end_still_answers() -> None:
    releases = [release(1), release(2)]
    history = History(
        began_at=BEGAN,
        suggestions=suggestion_lines(
            r1="2026-08-06T21:00:00Z", r2="2026-08-07T21:00:00Z"
        ),
    )

    suggestions = ranked(releases, history, at=NOW, repeat_after=FORTNIGHT)

    assert len(suggestions) == 2
    assert all(suggestion.held_back for suggestion in suggestions)


BEGAN = datetime(2026, 1, 1, tzinfo=UTC)
NOW = datetime(2026, 8, 8, 21, tzinfo=UTC)
FORTNIGHT = timedelta(days=14)


def test_nothing_is_held_back_without_a_window() -> None:
    releases = [release(1), release(2)]
    history = History(
        began_at=BEGAN, suggestions=suggestion_lines(r1="2026-08-06T21:00:00Z")
    )

    suggestions = ranked(releases, history, at=NOW)

    assert not any(suggestion.held_back for suggestion in suggestions)


def suggestion_lines(**at: str) -> tuple[SuggestionLine, ...]:
    return tuple(
        SuggestionLine(datetime.fromisoformat(moment), int(release_id.lstrip("r")))
        for release_id, moment in at.items()
    )


def test_what_usually_plays_at_this_hour_breaks_a_tie() -> None:
    releases = [
        release(1, genres=("Jazz",)),
        release(2, genres=("Rock",)),
        release(3, genres=("Jazz",)),
    ]
    history = History(
        began_at=BEGAN,
        plays={3: at("2026-07-01T21:00:00Z", "2026-07-08T22:00:00Z")},
    )

    suggestions = ranked(releases, history, at=EVENING)

    assert order(suggestions) == [1, 2, 3]
    assert suggestions[0].fits_hour == 1.0


def order(suggestions: Sequence[Suggestion]) -> list[int]:
    return [suggestion.release.discogs_id for suggestion in suggestions]


def test_a_morning_habit_says_nothing_about_the_evening() -> None:
    jazz, rock = release(1, genres=("Jazz",)), release(2, genres=("Rock",))
    history = History(began_at=BEGAN, plays={3: at("2026-07-01T08:00:00Z")})

    suggestions = ranked([jazz, rock], history, at=EVENING, seed="x")

    assert all(suggestion.fits_hour == 0 for suggestion in suggestions)


EVENING = datetime(2026, 8, 8, 21, 0, tzinfo=UTC)


def test_the_hour_wraps_around_midnight() -> None:
    releases = [release(1, genres=("Jazz",)), release(2, genres=("Jazz",))]
    history = History(began_at=BEGAN, plays={2: at("2026-07-01T23:30:00Z")})

    suggestions = ranked(releases, history, at=datetime(2026, 8, 9, 0, 30, tzinfo=UTC))

    assert suggestions[0].fits_hour == 1.0


def test_the_hour_is_read_in_the_listeners_zone() -> None:
    pacific = timezone(timedelta(hours=-8))
    history = History(began_at=BEGAN, plays={2: at("2026-07-02T05:00:00Z")})
    releases = [release(1, genres=("Jazz",)), release(2, genres=("Jazz",))]

    suggestions = ranked(
        releases, history, at=datetime(2026, 8, 9, 5, tzinfo=UTC), zone=pacific
    )

    assert suggestions[0].fits_hour == 1.0


def test_each_play_s_hour_is_read_by_the_offset_in_force_when_it_played() -> None:
    history = History(began_at=BEGAN, plays={2: at("2026-01-15T04:00:00Z")})
    releases = [release(1, genres=("Jazz",)), release(2, genres=("Jazz",))]

    suggestions = ranked(
        releases,
        history,
        at=datetime(2026, 8, 9, 0, tzinfo=UTC),
        zone=ZoneInfo("America/New_York"),
    )

    assert suggestions[0].fits_hour == 1.0


def at(*moments: str) -> ReleasePlays:
    return ReleasePlays(at=tuple(datetime.fromisoformat(m) for m in moments))


def test_nothing_fits_an_hour_without_a_moment_to_read() -> None:
    releases = [release(1), release(2)]

    assert all(suggestion.fits_hour == 0 for suggestion in ranked(releases, history()))


def release(
    discogs_id: int,
    *,
    genres: tuple[str, ...] = ("Rock",),
    styles: tuple[str, ...] = (),
    added: str | None = None,
    rating: int | None = None,
    master_id: int | None = None,
) -> Release:
    return Release(
        discogs_id=discogs_id,
        title=f"Record {discogs_id}",
        artist="Artist",
        genres=genres,
        styles=styles,
        date_added=added,
        rating=rating,
        master_id=master_id,
    )


def history(*, began: datetime | None = BEGAN, **played: str) -> History:
    return History(
        began_at=began,
        plays={
            int(release_id.lstrip("r")): ReleasePlays(at=(datetime.fromisoformat(at),))
            for release_id, at in played.items()
        },
    )


def ranked(
    releases: Sequence[Release],
    history: History,
    *,
    just_played_release: Release | None = None,
    at: datetime | None = None,
    repeat_after: timedelta = timedelta(0),
    seed: str | None = None,
    zone: tzinfo = UTC,
) -> list[Suggestion]:
    """``at`` defaults to ``NOW``, and ``zone`` to UTC."""
    return rank(
        releases,
        history,
        just_played_release=just_played_release,
        at=NOW if at is None else at,
        repeat_after=repeat_after,
        seed=seed,
        zone=zone,
    )
