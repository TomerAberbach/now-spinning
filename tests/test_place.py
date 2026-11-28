import pytest

from now_spinning.place import Geography, Place, km_between
from now_spinning.units import Units


def test_a_place_down_the_road_is_a_few_kilometers_off() -> None:
    assert km_between(HAARLEM, AMSTERDAM) == pytest.approx(17.6, abs=0.1)


def test_a_place_across_an_ocean_is_thousands_of_kilometers_off() -> None:
    assert 6500 < km_between(NASHVILLE, AMSTERDAM) < 7500


HAARLEM = Place(latitude=52.3874, longitude=4.6462)
NASHVILLE = Place(latitude=36.1627, longitude=-86.7816)


def test_a_geography_measures_to_the_companies_it_has_placed() -> None:
    geography = Geography({7: HAARLEM}, AMSTERDAM)

    assert geography.distance_to(7) == "11 miles"
    assert geography.distance_to(8) is None


def test_a_geography_writes_the_distance_in_its_units() -> None:
    assert Geography({7: HAARLEM}, AMSTERDAM, Units.METRIC).distance_to(7) == (
        "18 kilometers"
    )


AMSTERDAM = Place(latitude=52.3676, longitude=4.9041)
