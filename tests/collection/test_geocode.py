from itertools import pairwise

import httpx2
import pytest

from now_spinning.collection.geocode import (
    NominatimGeocoder,
    address_queries,
    postcode_agrees,
)
from now_spinning.collection.pacing import Pacer
from now_spinning.collection.places import Place
from now_spinning.http import USER_AGENT, open_client
from tests.collection.fakes import NO_THROTTLE, VirtualTime, paced


def test_a_note_and_a_phone_number_are_not_part_of_an_address() -> None:
    assert address_queries(URP)[0] == "453 Allied Drive, Nashville, TN 37211, USA"


def test_the_line_naming_the_company_is_not_part_of_where_it_is() -> None:
    assert address_queries(MPO)[0] == (
        "6228 Boulevard de l'Europe, 53700 Villaines-la-Juhel, France"
    )


MPO = "MPO International\n6228 Boulevard de l'Europe\n53700 Villaines-la-Juhel\nFrance"


def test_a_broader_query_follows_the_precise_one() -> None:
    assert address_queries(URP) == [
        "453 Allied Drive, Nashville, TN 37211, USA",
        "Nashville, TN 37211, USA",
    ]


URP = "[Since 2017]\n453 Allied Drive\nNashville, TN 37211\nUSA\n+1 (615) 259-9396"


def test_several_lines_naming_the_company_are_not_where_it_is() -> None:
    contact = (
        "Pallas Group\nPallas GmbH\nMastering Department\n"
        "Zum Panrepel 44\n28307 Bremen\nGermany"
    )

    assert address_queries(contact)[0] == "Zum Panrepel 44, 28307 Bremen, Germany"


def test_only_the_first_address_in_a_contact_is_asked() -> None:
    contact = (
        "Client Center:\r\n136 Geary Avenue, Unit 217\r\nToronto, ON\r\nCanada"
        "\r\n\r\nWarehouse & Pickup:\r\n3260 South Service Road West,\r\n"
        "Oakville, ON L6L 0B1\r\nCanada\r\n\r\n(289) 635-1811"
    )

    assert address_queries(contact) == [
        "136 Geary Avenue, Unit 217, Toronto, ON, Canada",
        "Toronto, ON, Canada",
    ]


def test_a_web_address_is_not_part_of_an_address() -> None:
    contact = (
        "GZ Media, a.s.\nTovární 340\n267 12 Loděnice\nCzech Republic\nwww.gzmedia.com"
    )

    assert address_queries(contact)[-1] == "267 12 Loděnice, Czech Republic"


def test_a_country_alone_is_never_asked() -> None:
    contact = "Van Gelder Studio\n25 Prospect Ave.\nHackensack, NJ 07601\nU.S.A."

    assert address_queries(contact) == [
        "25 Prospect Ave., Hackensack, NJ 07601, USA",
        "Hackensack, NJ 07601, USA",
    ]


def test_a_number_from_before_all_digit_dialling_is_not_part_of_an_address() -> None:
    contact = "[obsolete]\n149 North Franklin Street\nHempstead, New York\nIV 5-5066"

    assert address_queries(contact) == [
        "149 North Franklin Street, Hempstead, New York",
        "Hempstead, New York",
    ]


def test_a_contact_block_with_no_address_in_it_is_asked_nothing() -> None:
    assert address_queries("(defunct)\ninfo@example.com") == []


def test_a_client_we_open_names_us_to_whoever_answers() -> None:
    client = open_client(timeout_s=5.0)

    assert client.headers["User-Agent"] == USER_AGENT


async def test_an_address_nominatim_finds_is_placed() -> None:
    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(200, json=[{"lat": "52.38", "lon": "4.64"}])
    )

    place = await _geocoder(transport).geocode(HAARLEM_CONTACT)

    assert place == Place(latitude=52.38, longitude=4.64)


async def test_a_place_outside_the_postcode_named_is_passed_over() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if "Seventh" in request.url.params["q"]:
            pelham = {"lat": "40.91", "lon": "-73.81", "address": {"postcode": "10803"}}
            return httpx2.Response(200, json=[pelham])
        return httpx2.Response(200, json=[{"lat": "40.71", "lon": "-74.01"}])

    place = await _geocoder(httpx2.MockTransport(answer)).geocode(
        "799 Seventh Avenue\nNew York, NY 10019"
    )

    assert place == Place(latitude=40.71, longitude=-74.01)


async def test_a_five_digit_house_number_is_not_taken_for_a_postcode() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        westwood = {"lat": "34.06", "lon": "-118.43", "address": {"postcode": "90024"}}
        return httpx2.Response(200, json=[westwood])

    place = await _geocoder(httpx2.MockTransport(answer)).geocode(
        "10880 Wilshire Blvd\nLos Angeles, CA"
    )

    assert place == Place(latitude=34.06, longitude=-118.43)


def test_a_postcode_after_the_street_is_still_checked() -> None:
    assert not postcode_agrees("Musterstrasse 5, 10115 Berlin", "80331")
    assert postcode_agrees("Musterstrasse 5, 10115 Berlin", "10115")


async def test_an_address_nominatim_finds_nothing_for_is_unplaced() -> None:
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json=[]))

    assert await _geocoder(transport).geocode(HAARLEM_CONTACT) is None


async def test_nominatim_failing_to_answer_is_raised_rather_than_unplaced() -> None:
    transport = httpx2.MockTransport(lambda request: httpx2.Response(503))

    with pytest.raises(httpx2.HTTPStatusError):
        await _geocoder(transport).geocode(HAARLEM_CONTACT)


async def test_nominatim_unreachable_is_raised_rather_than_unplaced() -> None:
    def _unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("unreachable", request=request)

    with pytest.raises(httpx2.ConnectError):
        await _geocoder(httpx2.MockTransport(_unreachable)).geocode(HAARLEM_CONTACT)


async def test_queries_are_spaced_across_blocks() -> None:
    virtual_time = VirtualTime()
    asked_at: list[float] = []

    def _find_nothing(request: httpx2.Request) -> httpx2.Response:
        asked_at.append(virtual_time.now)
        return httpx2.Response(200, json=[])

    interval_s = 1.0
    geocoder = NominatimGeocoder(
        transport=httpx2.MockTransport(_find_nothing),
        pacer=paced(virtual_time, interval_s),
    )

    await geocoder.geocode(HAARLEM_CONTACT)
    await geocoder.geocode(HAARLEM_CONTACT)

    assert len(asked_at) == 2 * len(address_queries(HAARLEM_CONTACT))
    assert all(later - earlier >= interval_s for earlier, later in pairwise(asked_at))


def _geocoder(transport: httpx2.MockTransport) -> NominatimGeocoder:
    return NominatimGeocoder(transport=transport, pacer=Pacer(NO_THROTTLE))


HAARLEM_CONTACT = "Record Industry\nKoepellaan 12\n2011 Haarlem\nNetherlands"
