from datetime import UTC, datetime

import pytest

from now_spinning.collection.release import Release, Track, VinylFormat
from now_spinning.stats.groove import groove_traced
from tests import fakes

AT = datetime(2026, 10, 14, 20, 0, tzinfo=UTC)


def test_an_hour_of_a_twelve_inch_is_two_thousand_turns_and_most_of_a_mile() -> None:
    groove = groove_traced(
        [fakes.playback_line(AT, hours=1)], [pressed(VinylFormat(sides=2))]
    )

    assert groove.turns == 2000
    assert groove.km == pytest.approx(1.299, abs=0.001)


@pytest.mark.parametrize(
    "vinyl_format,turns",
    [
        (VinylFormat(sides=2, diameter_in=7), 2700),
        (VinylFormat(sides=2, diameter_in=12, rpm=45), 2700),
        (VinylFormat(sides=2, diameter_in=10), 2000),
        (None, 2000),
    ],
    ids=["a 7-inch at 45", "a listed speed", "a 10-inch at 33", "no format"],
)
def test_a_record_turns_at_its_listed_speed_or_its_sizes(
    vinyl_format: VinylFormat | None, turns: int
) -> None:
    groove = groove_traced(
        [fakes.playback_line(AT, hours=1)],
        [] if vinyl_format is None else [pressed(vinyl_format)],
    )

    assert groove.turns == turns


def test_a_smaller_record_traces_less_groove_a_turn() -> None:
    twelve_inch = groove_traced(
        [fakes.playback_line(AT, hours=1)], [pressed(VinylFormat(sides=2))]
    )
    ten_inch = groove_traced(
        [fakes.playback_line(AT, hours=1)],
        [pressed(VinylFormat(sides=2, diameter_in=10))],
    )

    assert ten_inch.km < twelve_inch.km


def test_each_playback_counts_once() -> None:
    groove = groove_traced(
        [fakes.playback_line(AT, hours=1), fakes.playback_line(AT, hours=0.5)],
        [pressed(VinylFormat(sides=2))],
    )

    assert groove.turns == 3000


def pressed(vinyl_format: VinylFormat) -> Release:
    """The release the playbacks are of, with a side A."""
    return Release(
        discogs_id=1,
        title="Title",
        artist="Artist",
        tracks=(Track(position="A1", title="One"),),
        formats=(vinyl_format,),
    )
