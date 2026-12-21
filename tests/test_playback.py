import pytest

from now_spinning.playback import TrackInfo, clock_text


@pytest.mark.parametrize(
    ("ms", "expected"),
    [
        (252_000, "4:12"),
        (9_000, "0:09"),
        (3_750_000, "1:02:30"),
        (-4_000, "0:00"),
    ],
)
def test_a_length_reads_the_way_a_sleeve_prints_one(ms: int, expected: str) -> None:
    assert clock_text(ms) == expected


@pytest.mark.parametrize(
    ("side", "position", "number"),
    [("A", "A2", "2"), ("B", "b12", "12"), ("C", "C/D1", "1"), ("", "3", "3")],
)
def test_a_track_is_numbered_by_its_position_without_the_side(
    side: str, position: str, number: str
) -> None:
    track = TrackInfo(side=side, position=position, index=9, title="", duration_ms=None)

    assert track.number == number
