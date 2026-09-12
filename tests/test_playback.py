import pytest

from now_spinning.playback import clock_text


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
