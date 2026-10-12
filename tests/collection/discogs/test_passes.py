from pathlib import Path
from typing import Any

import httpx2
import pytest

from now_spinning.collection.discogs import DiscogsSource, UnexpectedPayload
from now_spinning.collection.pacing import Pacer
from now_spinning.config import DiscogsConfig
from now_spinning.journal.reader import of_kind
from tests.collection.discogs.fakes import (
    FakeDiscogs,
    listing_entry,
    release_document,
    source_over,
)
from tests.collection.fakes import NO_THROTTLE


async def test_fetch_merges_multiple_collections_and_keeps_shared_releases_once() -> (
    None
):
    discogs = FakeDiscogs(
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
        discogs, DiscogsConfig(usernames=["tomer", "partner"])
    ).fetch_all()

    assert [release.discogs_id for release in releases] == [1, 2, 3]
    assert discogs.releases_fetched == [1, 2, 3]


async def test_fetch_pages_through_a_collection_larger_than_one_page() -> None:
    listing_documents = [listing_entry(i) for i in range(1, 6)]
    discogs = FakeDiscogs(
        collections={"tomer": listing_documents},
        releases={i: release_document(i, f"AlbumSession {i}") for i in range(1, 6)},
        per_page=2,
    )

    releases = await source_over(discogs, DiscogsConfig()).fetch_all()

    assert [release.discogs_id for release in releases] == [1, 2, 3, 4, 5]


async def test_fetch_asks_who_the_token_belongs_to_when_none_is_configured() -> None:
    discogs = FakeDiscogs(collections={"tomer": []}, identity="tomer")

    await source_over(discogs, DiscogsConfig()).fetch_all()

    assert discogs.paths[0] == "/oauth/identity"


async def test_additions_fetch_returns_only_releases_not_already_known() -> None:
    bought_today = 2
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(bought_today)]},
        releases={bought_today: release_document(bought_today, "Bought Today")},
    )

    releases = await source_over(discogs, DiscogsConfig()).fetch_added({1})

    assert [release.discogs_id for release in releases] == [bought_today]
    assert discogs.releases_fetched == [bought_today]


async def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it() -> None:
    discogs = FakeDiscogs(collections={"tomer": [listing_entry(2, format_name="CD")]})

    releases = await source_over(discogs, DiscogsConfig()).fetch_added({1})

    assert not releases
    assert discogs.releases_fetched == []


async def test_additions_fetch_reads_one_page_of_a_long_collection() -> None:
    listing_documents = [listing_entry(i) for i in range(1, 6)]
    discogs = FakeDiscogs(
        collections={"tomer": listing_documents},
        releases={5: release_document(5, "Bought Today")},
        per_page=2,
    )

    releases = await source_over(discogs, DiscogsConfig()).fetch_added({1, 2, 3, 4})

    assert [release.discogs_id for release in releases] == [5]
    assert discogs.paths.count("/users/tomer/collection/folders/0/releases") == 1


async def test_a_release_discogs_no_longer_serves_is_skipped_and_journaled(
    journal_file: Path,
) -> None:
    merged_away = 2
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(merged_away)]},
        releases={1: release_document(1, "Still Served")},
    )

    releases = await source_over(discogs).fetch_all()

    assert [release.discogs_id for release in releases] == [1]
    (skipped,) = of_kind(journal_file, "collection.release_unavailable")
    assert (skipped["release_id"], skipped["status"]) == (merged_away, 404)


async def test_a_release_discogs_no_longer_serves_is_asked_for_once_per_process() -> (
    None
):
    merged_away = 2
    discogs = FakeDiscogs(collections={"tomer": [listing_entry(merged_away)]})
    source = source_over(discogs)

    await source.fetch_added(set())
    await source.fetch_added(set())

    assert discogs.paths.count(f"/releases/{merged_away}") == 1


async def test_a_release_whose_master_is_gone_comes_back_undated() -> None:
    document = release_document(1, "Orphaned") | {"master_id": 99, "year": 1977}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await source_over(discogs).fetch_all()

    assert (release.year, release.original_year) == (1977, None)


async def test_a_page_that_lists_no_releases_at_all_is_an_error() -> None:
    with pytest.raises(UnexpectedPayload):
        await _source(_answering({"message": "You are not authorized"})).fetch_all()


async def test_a_listed_release_without_an_id_is_an_error() -> None:
    page_document: dict[str, Any] = {
        "pagination": {"pages": 1},
        "releases": [{"basic_information": {}}],
    }

    with pytest.raises(UnexpectedPayload):
        await _source(_answering(page_document)).fetch_all()


def _source(transport: httpx2.MockTransport) -> DiscogsSource:
    return DiscogsSource(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        transport=transport,
        pacer=Pacer(NO_THROTTLE),
    )


def _answering(document: dict[str, Any]) -> httpx2.MockTransport:
    return httpx2.MockTransport(lambda request: httpx2.Response(200, json=document))


async def test_a_company_page_answers_its_contact_block_under_the_token() -> None:
    discogs = FakeDiscogs(
        collections={"tomer": []},
        labels={7: {"id": 7, "name": "Record Industry", "contact_info": "Haarlem"}},
    )

    contact = await source_over(discogs).contact(7)

    assert contact == "Haarlem"
    assert discogs.paths == ["/labels/7"]
    assert discogs.tokens == ["Discogs token=token"]


async def test_a_company_page_without_a_contact_block_answers_nothing() -> None:
    discogs = FakeDiscogs(collections={"tomer": []}, labels={7: {"id": 7}})

    assert await source_over(discogs).contact(7) is None


async def test_a_company_discogs_has_no_page_for_answers_nothing() -> None:
    discogs = FakeDiscogs(collections={"tomer": []})

    assert await source_over(discogs).contact(7) is None


async def test_a_company_page_discogs_fails_to_serve_is_raised_rather_than_empty() -> (
    None
):
    source = _source(httpx2.MockTransport(lambda request: httpx2.Response(500)))

    with pytest.raises(httpx2.HTTPStatusError):
        await source.contact(7)
