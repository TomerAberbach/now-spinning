from now_spinning.collection.places import Place
from now_spinning.notify.eink.cities import City, city_as_far, listed_cities

HOME = Place(latitude=34.0522, longitude=-118.2437)
"""Los Angeles."""

LOS_ANGELES = City("Los Angeles", HOME, 3_900_000)
PASADENA = City("Pasadena, California", Place(34.1478, -118.1445), 140_000)
INGLEWOOD = City("Inglewood", Place(33.9617, -118.3531), 107_000)
LONG_BEACH = City("Long Beach", Place(33.767, -118.1892), 460_000)
CITIES = (LOS_ANGELES, PASADENA, INGLEWOOD, LONG_BEACH)


def test_the_most_populous_city_about_as_far_is_the_one_named() -> None:
    assert city_as_far(9.5, HOME, CITIES) == PASADENA


def test_a_city_more_than_a_tenth_off_is_passed_over() -> None:
    assert city_as_far(21, HOME, CITIES) == LONG_BEACH
    assert city_as_far(14, HOME, CITIES) is None


def test_the_city_home_is_in_is_never_the_answer() -> None:
    assert city_as_far(0, HOME, CITIES) is None


def test_the_listed_cities_are_read_from_the_copied_list() -> None:
    assert len(listed_cities()) > 1000
