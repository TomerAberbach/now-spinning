from typing import Any

import httpx2
import pytest

from now_spinning.collection.discogs import DiscogsSource, UnexpectedPayload
from now_spinning.config import DiscogsConfig
from tests.collection.discogs.fakes import (
    NO_THROTTLE,
    FakeDiscogs,
    listing_entry,
    release_document,
    source_over,
)


async def test_fetch_merges_multiple_collections_and_keeps_shared_releases_once() -> (
    None
):
    fake = FakeDiscogs(
        collections={
            "tomer": [listing_entry(1), listing_entry(2)],
            "partner": [listing_entry(1), listing_entry(3)],
        },
        releases={
            1: release_document(1, "Shared AlbumSession"),
            2: release_document(2, "Tomer Only"),
            3: release_document(3, "Partner Only"),
        },
    )

    releases = await source_over(
        fake, DiscogsConfig(usernames=["tomer", "partner"])
    ).fetch_all()

    assert [r.discogs_id for r in releases] == [1, 2, 3]
    assert fake.releases_fetched == [1, 2, 3]


async def test_fetch_pages_through_a_collection_larger_than_one_page() -> None:
    listing = [listing_entry(i) for i in range(1, 6)]
    fake = FakeDiscogs(
        collections={"tomer": listing},
        releases={i: release_document(i, f"AlbumSession {i}") for i in range(1, 6)},
        per_page=2,
    )

    releases = await source_over(fake, DiscogsConfig()).fetch_all()

    assert [r.discogs_id for r in releases] == [1, 2, 3, 4, 5]


async def test_fetch_asks_who_the_token_belongs_to_when_none_is_configured() -> None:
    fake = FakeDiscogs(collections={"tomer": []}, identity="tomer")

    await source_over(fake, DiscogsConfig()).fetch_all()

    assert fake.paths[0] == "/oauth/identity"


async def test_additions_fetch_returns_only_releases_not_already_known() -> None:
    bought_today = 2
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(bought_today)]},
        releases={bought_today: release_document(bought_today, "Bought Today")},
    )

    releases = await source_over(fake, DiscogsConfig()).fetch_added({1})

    assert [r.discogs_id for r in releases] == [bought_today]
    assert fake.releases_fetched == [bought_today]


async def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it() -> None:
    fake = FakeDiscogs(collections={"tomer": [listing_entry(2, format_name="CD")]})

    releases = await source_over(fake, DiscogsConfig()).fetch_added({1})

    assert not releases
    assert fake.releases_fetched == []


async def test_additions_fetch_reads_one_page_of_a_long_collection() -> None:
    listing = [listing_entry(i) for i in range(1, 6)]
    fake = FakeDiscogs(
        collections={"tomer": listing},
        releases={5: release_document(5, "Bought Today")},
        per_page=2,
    )

    releases = await source_over(fake, DiscogsConfig()).fetch_added({1, 2, 3, 4})

    assert [r.discogs_id for r in releases] == [5]
    assert fake.paths.count("/users/tomer/collection/folders/0/releases") == 1


def _answering(payload: dict[str, Any]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(200, json=payload)
        )
    )


async def test_a_page_that_lists_no_releases_at_all_is_an_error() -> None:
    with pytest.raises(UnexpectedPayload):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=_answering({"message": "You are not authorized"}),
            rate_limit=NO_THROTTLE,
        ).fetch_all()


async def test_a_listed_release_without_an_id_is_an_error() -> None:
    listing: dict[str, Any] = {
        "pagination": {"pages": 1},
        "releases": [{"basic_information": {}}],
    }

    with pytest.raises(UnexpectedPayload):
        await DiscogsSource(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=_answering(listing),
            rate_limit=NO_THROTTLE,
        ).fetch_all()


async def test_a_company_page_answers_its_contact_block_under_the_token() -> None:
    fake = FakeDiscogs(
        collections={"tomer": []},
        labels={7: {"id": 7, "name": "Record Industry", "contact_info": "Haarlem"}},
    )

    contact = await source_over(fake).contact(7)

    assert contact == "Haarlem"
    assert fake.paths == ["/labels/7"]
    assert fake.tokens == ["Discogs token=token"]


async def test_a_company_page_without_a_contact_block_answers_nothing() -> None:
    fake = FakeDiscogs(collections={"tomer": []}, labels={7: {"id": 7}})

    assert await source_over(fake).contact(7) is None


async def test_a_company_discogs_has_no_page_for_answers_nothing() -> None:
    fake = FakeDiscogs(collections={"tomer": []})

    assert await source_over(fake).contact(7) is None
