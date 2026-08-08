"""What to put on next: what decides it, and what breaks a tie."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta, timezone

from now_spinning.collection.release import Release
from now_spinning.notify.history import History, Played
from now_spinning.recommend import Suggestion, rank

BEGAN = datetime(2026, 1, 1, tzinfo=UTC)


def release(
    discogs_id: int,
    *,
    genres: tuple[str, ...] = ("Rock",),
    styles: tuple[str, ...] = (),
    added: str | None = None,
    rating: int | None = None,
) -> Release:
    return Release(
        discogs_id=discogs_id,
        title=f"Record {discogs_id}",
        artist="Artist",
        genres=genres,
        styles=styles,
        date_added=added,
        rating=rating,
    )


def history(*, began: datetime | None = BEGAN, **played: str) -> History:
    """A history that began at ``began`` and last saw each record when said.

    Keyword names are release ids, since a test reads better naming the
    record than building a line.
    """
    return History(
        began_at=began,
        records={
            int(release_id.lstrip("r")): Played(at=(datetime.fromisoformat(at),))
            for release_id, at in played.items()
        },
    )


def order(suggestions: Sequence[Suggestion]) -> list[int]:
    return [s.release.discogs_id for s in suggestions]


# -- what decides it ----------------------------------------------------------


def test_the_record_longest_unplayed_comes_first() -> None:
    shelf = [release(1), release(2), release(3)]

    ranked = rank(
        shelf,
        history(
            r1="2026-06-01T20:00:00Z",
            r2="2026-02-01T20:00:00Z",
            r3="2026-04-01T20:00:00Z",
        ),
    )

    assert order(ranked) == [2, 3, 1]


def test_a_record_the_history_never_saw_comes_before_one_it_did() -> None:
    """It was played before anything was watching, or never, and either way
    that is longer ago than anything the history holds."""
    shelf = [release(1), release(2)]

    ranked = rank(shelf, history(r1="2026-06-01T20:00:00Z"))

    assert order(ranked) == [2, 1]


def test_a_record_bought_after_a_play_is_not_the_longer_unplayed_one() -> None:
    """Owning it since Tuesday is no reason to think it has waited longer
    than a record played in March: it could not have been played before it
    was on the shelf."""
    shelf = [release(1, added="2026-07-01T00:00:00+00:00"), release(2)]

    ranked = rank(shelf, history(r2="2026-03-01T20:00:00Z"))

    assert order(ranked) == [2, 1]


def test_the_record_just_played_is_not_suggested() -> None:
    just_played = release(1)

    ranked = rank([just_played, release(2)], history(), just_played=just_played)

    assert order(ranked) == [2]


# -- how alike is measured ----------------------------------------------------


def test_a_rare_shared_style_beats_a_common_one() -> None:
    """Sharing a style three records carry says far more than sharing one
    half the shelf carries."""
    playing = release(1, styles=("Neo Soul", "Pop Rock"))
    shelf = [
        playing,
        release(2, styles=("Pop Rock",)),
        release(3, styles=("Neo Soul",)),
        *[release(i, styles=("Pop Rock",)) for i in range(10, 20)],
    ]

    ranked = rank(shelf, history(), just_played=playing)

    assert order(ranked)[0] == 3


def test_a_shared_genre_ranks_a_record_that_shares_no_style() -> None:
    """Nothing is filtered out, so the shelf still answers when what just
    played shares a style with none of it."""
    playing = release(1, genres=("Jazz",), styles=("Modal",))
    shelf = [playing, release(2, genres=("Jazz",)), release(3, genres=("Rock",))]

    ranked = rank(shelf, history(), just_played=playing)

    assert order(ranked) == [2, 3]


def test_records_played_the_same_day_are_separated_by_what_just_played() -> None:
    """The day orders them and the moment does not, or every record would
    sit in a bucket of its own and being alike could never decide anything.
    Here the Jazz record played later in the same afternoon."""
    playing = release(1, genres=("Jazz",))
    shelf = [playing, release(2, genres=("Rock",)), release(3, genres=("Jazz",))]

    ranked = rank(
        shelf,
        history(r2="2026-03-01T14:00:00Z", r3="2026-03-01T17:30:00Z"),
        just_played=playing,
    )

    assert order(ranked) == [3, 2]


def test_a_record_played_a_day_earlier_still_comes_first() -> None:
    """The day is coarse, not ignored: being alike breaks a tie rather than
    outranking a record that has waited longer."""
    playing = release(1, genres=("Jazz",))
    shelf = [playing, release(2, genres=("Rock",)), release(3, genres=("Jazz",))]

    ranked = rank(
        shelf,
        history(r2="2026-02-28T23:00:00Z", r3="2026-03-01T00:30:00Z"),
        just_played=playing,
    )

    assert order(ranked) == [2, 3]


def test_what_the_record_shares_is_reported() -> None:
    playing = release(1, genres=("Jazz",), styles=("Modal", "Cool Jazz"))
    other = release(2, genres=("Jazz",), styles=("Modal",))

    (suggestion,) = rank([playing, other], history(), just_played=playing)

    assert suggestion.shared == ("Jazz", "Modal")
    assert suggestion.affinity > 0


def test_a_record_sharing_nothing_is_still_suggested() -> None:
    playing = release(1, genres=("Jazz",))
    shelf = [playing, release(2, genres=("Rock",))]

    (suggestion,) = rank(shelf, history(), just_played=playing)

    assert suggestion.shared == ()
    assert suggestion.affinity == 0


# -- ties ---------------------------------------------------------------------


def test_a_better_rated_record_wins_a_tie() -> None:
    shelf = [release(1, rating=2), release(2, rating=5)]

    assert order(rank(shelf, history())) == [2, 1]


def test_an_unrated_record_beats_a_middling_one_and_loses_to_a_favourite() -> None:
    """Unrated is no opinion, and about half this shelf carries no rating,
    so ranking it last would bury half of it under every 1-star record."""
    shelf = [release(1, rating=2), release(2), release(3, rating=5)]

    assert order(rank(shelf, history())) == [3, 2, 1]


def test_the_seed_decides_what_nothing_else_does() -> None:
    """A fixed order would suggest the same record every night until
    someone gave in and played it."""
    shelf = [release(i) for i in range(1, 8)]

    monday = order(rank(shelf, history(), seed="2026-08-10"))
    tuesday = order(rank(shelf, history(), seed="2026-08-11"))

    assert monday != tuesday
    assert sorted(monday) == sorted(tuesday)


def test_the_same_seed_answers_the_same_way_twice() -> None:
    shelf = [release(i) for i in range(1, 8)]

    assert order(rank(shelf, history(), seed="x")) == order(
        rank(shelf, history(), seed="x")
    )


def test_an_empty_shelf_suggests_nothing() -> None:
    assert rank([], history()) == []


# -- suggesting the same record forever ---------------------------------------


NOW = datetime(2026, 8, 8, 21, tzinfo=UTC)
FORTNIGHT = timedelta(days=14)


def suggested(**at: str) -> dict[int, datetime]:
    return {
        int(release_id.lstrip("r")): datetime.fromisoformat(moment)
        for release_id, moment in at.items()
    }


def test_a_record_suggested_lately_waits_its_turn() -> None:
    """Declining a suggestion changes nothing about when the record last
    played, so without this it is put forward every night."""
    shelf = [release(1), release(2)]
    seen = History(began_at=BEGAN, suggested=suggested(r1="2026-08-06T21:00:00Z"))

    ranked = rank(shelf, seen, now=NOW, repeat_after=FORTNIGHT)

    assert order(ranked) == [2, 1]


def test_a_record_suggested_long_ago_is_suggested_again() -> None:
    shelf = [release(1), release(2)]
    seen = History(began_at=BEGAN, suggested=suggested(r1="2026-06-01T21:00:00Z"))

    ranked = rank(shelf, seen, now=NOW, repeat_after=FORTNIGHT, seed="x")

    assert not ranked[0].held_back


def test_a_shelf_suggested_end_to_end_still_answers() -> None:
    """Held back rather than dropped, so a suppression window longer than the
    shelf does not leave nothing to say."""
    shelf = [release(1), release(2)]
    seen = History(
        began_at=BEGAN,
        suggested=suggested(r1="2026-08-06T21:00:00Z", r2="2026-08-07T21:00:00Z"),
    )

    ranked = rank(shelf, seen, now=NOW, repeat_after=FORTNIGHT)

    assert len(ranked) == 2
    assert all(s.held_back for s in ranked)


def test_nothing_is_held_back_without_a_window() -> None:
    shelf = [release(1), release(2)]
    seen = History(began_at=BEGAN, suggested=suggested(r1="2026-08-06T21:00:00Z"))

    ranked = rank(shelf, seen, now=NOW)

    assert not any(s.held_back for s in ranked)


# -- what plays at this hour ---------------------------------------------------


def at(*moments: str) -> Played:
    return Played(at=tuple(datetime.fromisoformat(m) for m in moments))


EVENING = datetime(2026, 8, 8, 21, 0, tzinfo=UTC)


def test_what_usually_plays_at_this_hour_breaks_a_tie() -> None:
    """Two records equally overdue and alike in nothing else: the one whose
    kind turns up in the evenings goes first."""
    shelf = [
        release(1, genres=("Jazz",)),
        release(2, genres=("Rock",)),
        # Played two evenings running, which is what makes the evenings jazz.
        release(3, genres=("Jazz",)),
    ]
    evenings = History(
        began_at=BEGAN,
        records={3: at("2026-07-01T21:00:00Z", "2026-07-08T22:00:00Z")},
    )

    ranked = rank(shelf, evenings, now=EVENING)

    assert order(ranked) == [1, 2, 3]
    assert ranked[0].fits_hour == 1.0


def test_a_morning_habit_says_nothing_about_the_evening() -> None:
    jazz, rock = release(1, genres=("Jazz",)), release(2, genres=("Rock",))
    mornings = History(began_at=BEGAN, records={3: at("2026-07-01T08:00:00Z")})

    ranked = rank([jazz, rock], mornings, now=EVENING, seed="x")

    assert all(s.fits_hour == 0 for s in ranked)


def test_the_hour_wraps_around_midnight() -> None:
    """Half past eleven is an hour before half past midnight, not
    twenty-three of them."""
    shelf = [release(1, genres=("Jazz",)), release(2, genres=("Jazz",))]
    late = History(began_at=BEGAN, records={2: at("2026-07-01T23:30:00Z")})

    ranked = rank(shelf, late, now=datetime(2026, 8, 9, 0, 30, tzinfo=UTC))

    assert ranked[0].fits_hour == 1.0


def test_the_hour_is_read_in_the_zone_the_caller_carries() -> None:
    """A record played at nine in the evening local time is an evening
    record, whatever hour that is in UTC."""
    pacific = timezone(timedelta(hours=-8))
    evenings = History(began_at=BEGAN, records={2: at("2026-07-02T05:00:00Z")})
    shelf = [release(1, genres=("Jazz",)), release(2, genres=("Jazz",))]

    ranked = rank(shelf, evenings, now=datetime(2026, 8, 8, 21, tzinfo=pacific))

    assert ranked[0].fits_hour == 1.0


def test_nothing_fits_an_hour_without_a_moment_to_read() -> None:
    shelf = [release(1), release(2)]

    assert all(s.fits_hour == 0 for s in rank(shelf, history()))
