from now_spinning.collection.places import Place
from now_spinning.notify.eink.cities import City, city_as_far, listed_cities

HOME = Place(latitude=34.0522, longitude=-118.2437)
"""Los Angeles."""

LOS_ANGELES = City("Los Angeles", HOME, 3_900_000)
PASADENA = City("Pasadena, California", Place(34.1478, -118.1445), 140_000)
INGLEWOOD = City("Inglewood", Place(33.9617, -118.3531), 107_000)
LONG_BEACH = City("Long Beach", Place(33.767, -118.1892), 460_000)
CITIES = (LOS_ANGELES, PASADENA, INGLEWOOD, LONG_BEACH)


def test_the_most_populous_city_at_least_half_as_far_is_the_one_named() -> None:
    assert city_as_far(20, HOME, CITIES) == PASADENA
    assert city_as_far(40, HOME, CITIES) == LONG_BEACH


def test_a_city_farther_than_the_distance_is_passed_over() -> None:
    assert city_as_far(25, HOME, CITIES) == PASADENA


def test_short_of_a_city_half_as_far_the_farthest_is_named() -> None:
    assert city_as_far(100, HOME, CITIES) == LONG_BEACH


def test_the_city_home_is_in_is_never_the_answer() -> None:
    assert city_as_far(0, HOME, CITIES) is None
    assert city_as_far(10, HOME, CITIES) is None


def test_the_listed_cities_are_read_from_the_copied_list() -> None:
    assert len(listed_cities()) > 1000
