"""What of a contact block a geocoder can be asked, and who we say we are."""

from now_spinning.collection.geocode import address_queries
from now_spinning.http import USER_AGENT, OwnedClient

URP = "[Since 2017]\n453 Allied Drive\nNashville, TN 37211\nUSA\n+1 (615) 259-9396"
MPO = "MPO International\n6228 Boulevard de l'Europe\n53700 Villaines-la-Juhel\nFrance"


def test_a_note_and_a_phone_number_are_not_part_of_an_address() -> None:
    """A geocoder answers nothing for the whole block with them in."""
    assert address_queries(URP)[0] == "453 Allied Drive, Nashville, TN 37211, USA"


def test_the_line_naming_the_company_is_not_part_of_where_it_is() -> None:
    """A street address always contains a number, so leading lines without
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
