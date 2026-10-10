import json
from pathlib import Path

from now_spinning.collection.places import (
    Geography,
    Place,
    PlaceCache,
    Unplaced,
    miles_between,
)
from now_spinning.journal.reader import of_kind


def test_a_place_down_the_road_is_a_few_miles_off() -> None:
    assert miles_between(HAARLEM, AMSTERDAM) == 11


def test_a_place_across_an_ocean_is_thousands_of_miles_off() -> None:
    assert 4000 < miles_between(NASHVILLE, AMSTERDAM) < 4500


HAARLEM = Place(latitude=52.3874, longitude=4.6462)
NASHVILLE = Place(latitude=36.1627, longitude=-86.7816)


def test_a_geography_measures_to_the_companies_it_has_placed() -> None:
    geography = Geography({7: HAARLEM}, AMSTERDAM)

    assert geography.miles_to(7) == 11
    assert geography.miles_to(8) is None


AMSTERDAM = Place(latitude=52.3676, longitude=4.9041)


def test_a_place_looked_up_once_is_read_back_by_the_next_session(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    PlaceCache(path).remember(7, HAARLEM)

    assert PlaceCache.read(path).get(7) == HAARLEM


def test_a_company_that_could_not_be_placed_is_not_asked_about_again(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    PlaceCache(path).remember(7, None)

    assert PlaceCache.read(path).get(7) is Unplaced.UNPLACEABLE


def test_a_company_nobody_has_looked_up_is_unasked(tmp_path: Path) -> None:
    assert PlaceCache(tmp_path / "places.json").get(7) is Unplaced.UNASKED


def test_the_book_answers_the_places_of_the_companies_that_have_one(
    tmp_path: Path,
) -> None:
    place_cache = PlaceCache(tmp_path / "places.json")
    place_cache.remember(7, HAARLEM)
    place_cache.remember(8, None)

    assert place_cache.placed([7, 8, 9]) == {7: HAARLEM}


def test_a_missing_book_is_an_empty_one_rather_than_an_error(tmp_path: Path) -> None:
    assert PlaceCache.read(tmp_path / "nothing.json").get(7) is Unplaced.UNASKED


def test_an_unreadable_book_is_an_empty_one_rather_than_an_error(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text("{not json", encoding="utf-8")

    assert PlaceCache.read(path).get(7) is Unplaced.UNASKED


def test_an_entry_the_book_cannot_read_is_skipped_and_the_rest_kept(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text(json.dumps({"7": {"latitude": 1.0}, "8": None}), encoding="utf-8")

    place_cache = PlaceCache.read(path)
    assert place_cache.get(7) is Unplaced.UNASKED
    assert place_cache.get(8) is Unplaced.UNPLACEABLE


def test_an_unwritable_book_is_journaled_and_kept_in_memory(
    tmp_path: Path, journal_file: Path
) -> None:
    path = tmp_path / "places.json"
    path.mkdir()
    place_cache = PlaceCache(path)

    place_cache.remember(7, HAARLEM)
    place_cache.remember(8, None)

    assert place_cache.get(7) == HAARLEM
    (unwritable,) = of_kind(journal_file, "cache.unwritable")
    assert unwritable["path"] == str(path)
