from __future__ import annotations

from datetime import UTC, date, datetime

from now_spinning.collection.release import Release
from now_spinning.history import History, ReleasePlays
from now_spinning.stats.day_range import DayRange
from now_spinning.stats.plays import PlayedRelease, plays_of

PLAYED = Release(discogs_id=1, title="Played", artist="Artist", tracks=())
UNPLAYED = Release(discogs_id=2, title="Unplayed", artist="Artist", tracks=())


def test_a_releases_plays_are_those_from_the_first_day_through_the_last() -> None:
    before, first, last, after = (
        datetime(2026, 10, day, 23, 50, tzinfo=UTC) for day in (1, 2, 3, 4)
    )
    history = History(plays={1: ReleasePlays(at=(before, first, last, after))})
    days = DayRange(date(2026, 10, 2), date(2026, 10, 3))

    assert plays_of(history, [PLAYED, UNPLAYED], days, UTC) == [
        PlayedRelease(PLAYED, (first, last)),
        PlayedRelease(UNPLAYED, ()),
    ]
