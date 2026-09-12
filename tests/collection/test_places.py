"""Where a company is, how far that is, and what a failed lookup costs."""

import json
from pathlib import Path

from now_spinning.collection.places import (
    Geography,
    Home,
    Place,
    PlaceBook,
    Unplaced,
    miles_between,
)

HAARLEM = Place(latitude=52.3874, longitude=4.6462)
NASHVILLE = Place(latitude=36.1627, longitude=-86.7816)
AMSTERDAM = Home(latitude=52.3676, longitude=4.9041)


# -- how far off a place is -----------------------------------------------------


def test_a_place_down_the_road_is_a_few_miles_off() -> None:
    assert miles_between(HAARLEM, AMSTERDAM) == 11


def test_a_place_across_an_ocean_is_thousands_of_miles_off() -> None:
    assert 4000 < miles_between(NASHVILLE, AMSTERDAM) < 4500


def test_a_geography_measures_to_the_companies_it_has_placed() -> None:
    geography = Geography({7: HAARLEM}, AMSTERDAM)

    assert geography.miles_to(7) == 11
    assert geography.miles_to(8) is None


# -- what the book remembers ----------------------------------------------------


def test_a_place_looked_up_once_is_read_back_by_the_next_session(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    PlaceBook(path).remember(7, HAARLEM)

    assert PlaceBook.read(path).get(7) == HAARLEM


def test_a_company_that_could_not_be_placed_is_not_asked_about_again(
    tmp_path: Path,
) -> None:
    """Held as a looked-up nothing rather than as a gap, or a plant with no
    usable address is asked about at the end of every side it pressed."""
    path = tmp_path / "places.json"
    PlaceBook(path).remember(7, None)

    assert PlaceBook.read(path).get(7) is Unplaced.UNPLACEABLE


def test_a_company_nobody_has_looked_up_is_unasked(tmp_path: Path) -> None:
    assert PlaceBook(tmp_path / "places.json").get(7) is Unplaced.UNASKED


def test_the_book_answers_the_places_of_the_companies_that_have_one(
    tmp_path: Path,
) -> None:
    book = PlaceBook(tmp_path / "places.json")
    book.remember(7, HAARLEM)
    book.remember(8, None)

    assert book.placed([7, 8, 9]) == {7: HAARLEM}


def test_a_missing_book_is_an_empty_one_rather_than_an_error(tmp_path: Path) -> None:
    assert PlaceBook.read(tmp_path / "nothing.json").get(7) is Unplaced.UNASKED


def test_an_unreadable_book_is_an_empty_one_rather_than_an_error(
    tmp_path: Path,
) -> None:
    """Losing it costs the lookups again. Raising costs the session."""
    path = tmp_path / "places.json"
    path.write_text("{not json", encoding="utf-8")

    assert PlaceBook.read(path).get(7) is Unplaced.UNASKED


def test_an_entry_the_book_cannot_read_is_skipped_and_the_rest_kept(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text(json.dumps({"7": {"latitude": 1.0}, "8": None}), encoding="utf-8")

    book = PlaceBook.read(path)
    assert book.get(7) is Unplaced.UNASKED
    assert book.get(8) is Unplaced.UNPLACEABLE
