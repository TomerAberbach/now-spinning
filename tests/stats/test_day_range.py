from __future__ import annotations

from datetime import UTC, date, datetime

from now_spinning.history import History
from now_spinning.stats.day_range import DayRange
from now_spinning.stats.listening import seconds_by_day
from tests import fakes


def test_a_day_range_holds_the_listens_begun_from_its_first_day_through_its_last() -> (
    None
):
    history = History(
        listens=tuple(
            fakes.listen_line(datetime(2026, 10, day, 23, 50, tzinfo=UTC), minutes=20)
            for day in (1, 2, 3, 4)
        )
    )
    days = DayRange(date(2026, 10, 2), date(2026, 10, 3))

    listens = list(days.listens(history, UTC))

    assert [listen.started_at.day for listen in listens] == [2, 3]


def test_a_day_range_holds_the_playbacks_begun_from_its_first_day_to_its_last() -> None:
    history = History(
        playbacks=tuple(
            fakes.playback_line(datetime(2026, 10, day, 23, 50, tzinfo=UTC), hours=1)
            for day in (1, 2, 3, 4)
        )
    )
    days = DayRange(date(2026, 10, 2), date(2026, 10, 3))

    playbacks = list(days.playbacks(history, UTC))

    assert [playback.started_at.day for playback in playbacks] == [2, 3]


def test_the_seconds_by_day_are_one_a_day_of_the_range() -> None:
    listens = [fakes.listen_line(datetime(2026, 10, 2, 20, tzinfo=UTC), minutes=30)]
    days = DayRange(date(2026, 10, 1), date(2026, 10, 3))

    assert seconds_by_day(listens, days, UTC) == [0, 30 * 60, 0]
