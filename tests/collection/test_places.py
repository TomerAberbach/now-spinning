"""Where a company is, how far that is, and what a failed lookup costs."""

import json
from pathlib import Path

from now_spinning.collection.places import (
    Home,
    Place,
    PlaceBook,
    address_queries,
    miles_between,
)
from now_spinning.http import USER_AGENT, OwnedClient

HAARLEM = Place(latitude=52.3874, longitude=4.6462, name="Record Industry")
NASHVILLE = Place(latitude=36.1627, longitude=-86.7816, name="United Record Pressing")
AMSTERDAM = Home(latitude=52.3676, longitude=4.9041)


# -- how far off a place is -----------------------------------------------------


def test_a_place_down_the_road_is_a_few_miles_off() -> None:
    assert miles_between(HAARLEM, AMSTERDAM) == 11


def test_a_place_across_an_ocean_is_thousands_of_miles_off() -> None:
    assert 4000 < miles_between(NASHVILLE, AMSTERDAM) < 4500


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

    book = PlaceBook.read(path)
    assert book.known(7) is True
    assert book.get(7) is None


def test_a_company_never_looked_up_is_not_known(tmp_path: Path) -> None:
    assert PlaceBook(tmp_path / "places.json").known(7) is False


def test_a_missing_book_is_an_empty_one_rather_than_an_error(tmp_path: Path) -> None:
    assert PlaceBook.read(tmp_path / "nothing.json").known(7) is False


def test_an_unreadable_book_is_an_empty_one_rather_than_an_error(
    tmp_path: Path,
) -> None:
    """Losing it costs the lookups again. Raising costs the session."""
    path = tmp_path / "places.json"
    path.write_text("{not json", encoding="utf-8")

    assert PlaceBook.read(path).known(7) is False


def test_an_entry_the_book_cannot_read_is_skipped_and_the_rest_kept(
    tmp_path: Path,
) -> None:
    path = tmp_path / "places.json"
    path.write_text(json.dumps({"7": {"latitude": 1.0}, "8": None}), encoding="utf-8")

    book = PlaceBook.read(path)
    assert book.known(7) is False
    assert book.known(8) is True


# -- what of a contact block a geocoder can be asked ----------------------------

URP = "[Since 2017]\n453 Allied Drive\nNashville, TN 37211\nUSA\n+1 (615) 259-9396"
MPO = "MPO International\n6228 Boulevard de l'Europe\n53700 Villaines-la-Juhel\nFrance"


def test_a_note_and_a_phone_number_are_not_part_of_an_address() -> None:
    """A geocoder answers nothing for the whole block with them in."""
    assert address_queries(URP)[0] == "453 Allied Drive, Nashville, TN 37211, USA"


def test_the_line_naming_the_company_is_not_part_of_where_it_is() -> None:
    """A street address always carries a number, so leading lines without
    one are the company rather than the place."""
    assert address_queries(MPO)[0] == (
        "6228 Boulevard de l'Europe, 53700 Villaines-la-Juhel, France"
    )


def test_a_broader_query_follows_the_precise_one() -> None:
    """A plant whose street is not on the map is still in a town that is,
    and a town is a good enough answer for how far off it is."""
    assert address_queries(URP) == [
        "453 Allied Drive, Nashville, TN 37211, USA",
        "Nashville, TN 37211, USA",
        "USA",
    ]


def test_a_contact_block_with_no_address_in_it_is_asked_nothing() -> None:
    assert address_queries("(defunct)\ninfo@example.com") == []


# -- who we say we are ----------------------------------------------------------


def test_a_client_we_open_names_us_to_whoever_answers() -> None:
    """Discogs answers a generic client with a 403 and Nominatim asks for
    one that names the caller, so this is a condition of the request."""
    owned = OwnedClient.opened(timeout_s=5.0)

    assert owned.client.headers["User-Agent"] == USER_AGENT
