from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from now_spinning.history import History
from now_spinning.history.lines import FactLine, ListenLine, PlaybackLine
from now_spinning.stats.timeline import timeline

EVENING = datetime(2026, 1, 2, 20, tzinfo=UTC)


def test_a_days_sides_are_newest_first_with_their_listens_oldest_first() -> None:
    first = a_playback(at=0, minutes=20, side="A")
    second = a_playback(at=25, minutes=20, side="B")
    listens = [a_listen(at=m, minutes=5) for m in (0, 10, 25)]

    [day] = timeline(History(playbacks=(first, second), listens=tuple(listens)), UTC)

    assert [(side.side, side.listens) for side in day.sides] == [
        ("B", (listens[2],)),
        ("A", (listens[0], listens[1])),
    ]


def test_the_days_are_newest_first_in_the_zone_given() -> None:
    evening = a_playback(at=0, minutes=20)
    after_midnight_in_utc = a_playback(at=5 * 60, minutes=20)
    history = History(playbacks=(evening, after_midnight_in_utc))

    in_utc = timeline(history, UTC)
    in_new_york = timeline(history, timezone(timedelta(hours=-5)))

    assert [day.day for day in in_utc] == [date(2026, 1, 3), date(2026, 1, 2)]
    assert [day.day for day in in_new_york] == [date(2026, 1, 2)]


def test_a_track_dated_from_before_the_needle_drop_is_on_the_side_it_played_on() -> (
    None
):
    first = a_playback(at=0, minutes=20, side="A")
    second = a_playback(at=21, minutes=20, side="B")
    dropped_into = a_listen(at=19, minutes=9)

    [day] = timeline(History(playbacks=(first, second), listens=(dropped_into,)), UTC)

    assert [side.listens for side in day.sides] == [(dropped_into,), ()]


def test_listens_of_a_side_still_playing_are_one_side_with_no_end() -> None:
    ended = a_playback(at=0, minutes=20)
    playing = (a_listen(at=30, minutes=5), a_listen(at=35, minutes=5))

    [day] = timeline(History(playbacks=(ended,), listens=playing), UTC)

    assert [(side.ended_at is None, side.listens) for side in day.sides] == [
        (True, playing),
        (False, ()),
    ]


def test_listens_of_two_records_with_no_playback_are_two_sides() -> None:
    listens = (
        a_listen(at=0, minutes=5, release_id=1),
        a_listen(at=5, minutes=5, release_id=2),
    )

    [day] = timeline(History(listens=listens), UTC)

    assert [side.release_id for side in day.sides] == [2, 1]


def test_an_empty_history_has_no_days() -> None:
    assert timeline(History(), UTC) == []


def a_playback(
    *, at: float, minutes: float, side: str = "A", release_id: int = 1
) -> PlaybackLine:
    started_at = EVENING + timedelta(minutes=at)
    return PlaybackLine(
        started_at, started_at + timedelta(minutes=minutes), release_id, side
    )


def a_listen(*, at: float, minutes: float, release_id: int | None = 1) -> ListenLine:
    started_at = EVENING + timedelta(minutes=at)
    ended_at = started_at + timedelta(minutes=minutes)
    return ListenLine(started_at, ended_at, release_id, None, False)


def test_a_track_is_never_on_another_records_side() -> None:
    first = a_playback(at=0, minutes=20, release_id=1)
    second = a_playback(at=21, minutes=1, release_id=2)
    dropped_into = a_listen(at=18, minutes=4, release_id=2)

    [day] = timeline(History(playbacks=(first, second), listens=(dropped_into,)), UTC)

    assert [side.listens for side in day.sides] == [(dropped_into,), ()]


def test_an_unidentified_track_stays_with_the_side_it_is_heard_in() -> None:
    listens = (
        a_listen(at=0, minutes=5),
        a_listen(at=5, minutes=5, release_id=None),
        a_listen(at=10, minutes=5),
    )

    [day] = timeline(History(listens=listens), UTC)

    assert [(side.release_id, side.listens) for side in day.sides] == [(1, listens)]


@pytest.mark.parametrize(("ended_side", "ended_early"), [(True, False), (False, True)])
def test_a_side_that_stopped_before_the_run_out_ended_early(
    ended_side: bool, ended_early: bool
) -> None:
    playback = replace(a_playback(at=0, minutes=20), ended_side=ended_side)

    [day] = timeline(History(playbacks=(playback,)), UTC)

    assert day.sides[0].ended_early is ended_early


def test_a_fact_told_at_another_sides_end_is_not_on_this_one() -> None:
    playback = a_playback(at=0, minutes=20)
    fact = FactLine(EVENING + timedelta(minutes=50), 1, "shape", "group", "A fact")

    [day] = timeline(History(playbacks=(playback,), facts=(fact,)), UTC)

    assert day.sides[0].fact is None
