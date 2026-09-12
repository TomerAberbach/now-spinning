from now_spinning.collection.geocode import address_queries
from now_spinning.http import USER_AGENT, OwnedClient

URP = "[Since 2017]\n453 Allied Drive\nNashville, TN 37211\nUSA\n+1 (615) 259-9396"
MPO = "MPO International\n6228 Boulevard de l'Europe\n53700 Villaines-la-Juhel\nFrance"


def test_a_note_and_a_phone_number_are_not_part_of_an_address() -> None:
    assert address_queries(URP)[0] == "453 Allied Drive, Nashville, TN 37211, USA"


def test_the_line_naming_the_company_is_not_part_of_where_it_is() -> None:
    assert address_queries(MPO)[0] == (
        "6228 Boulevard de l'Europe, 53700 Villaines-la-Juhel, France"
    )


def test_a_broader_query_follows_the_precise_one() -> None:
    assert address_queries(URP) == [
        "453 Allied Drive, Nashville, TN 37211, USA",
        "Nashville, TN 37211, USA",
        "USA",
    ]


def test_several_lines_naming_the_company_are_not_where_it_is() -> None:
    contact = (
        "Pallas Group\nPallas GmbH\nMastering Department\n"
        "Zum Panrepel 44\n28307 Bremen\nGermany"
    )

    assert address_queries(contact)[0] == "Zum Panrepel 44, 28307 Bremen, Germany"


def test_a_contact_block_with_no_address_in_it_is_asked_nothing() -> None:
    assert address_queries("(defunct)\ninfo@example.com") == []


def test_a_client_we_open_names_us_to_whoever_answers() -> None:
    owned_client = OwnedClient.opened(timeout_s=5.0)

    assert owned_client.client.headers["User-Agent"] == USER_AGENT
