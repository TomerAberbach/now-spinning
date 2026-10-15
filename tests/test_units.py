import pytest

from now_spinning.units import Units


@pytest.mark.parametrize(
    "units,km,text",
    [
        (Units.IMPERIAL, 1.299, "0.8 miles"),
        (Units.IMPERIAL, 1.609344, "1 mile"),
        (Units.IMPERIAL, 663.05, "412 miles"),
        (Units.IMPERIAL, 7013.7, "4,358 miles"),
        (Units.METRIC, 1.299, "1.3 kilometers"),
        (Units.METRIC, 1.0, "1 kilometer"),
        (Units.METRIC, 9.96, "10 kilometers"),
        (Units.METRIC, 7013.7, "7,014 kilometers"),
    ],
)
def test_a_distance_is_written_to_a_tenth_while_under_ten(
    units: Units, km: float, text: str
) -> None:
    assert units.text(km) == text
