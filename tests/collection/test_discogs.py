"""Fetching the collection from Discogs, and caching what came back."""

from pathlib import Path
from typing import Any

import httpx2
import pytest

import now_spinning.collection.discogs as discogs
from now_spinning.collection.discogs import (
    _formats_are_vinyl,
    _primary_artist,
    fetch_collection,
    fetch_new_releases,
    load_cache,
    load_or_fetch_collection,
    save_cache,
)
from now_spinning.collection.release import Release, Track
from now_spinning.config import DiscogsConfig


@pytest.fixture(autouse=True)
def no_throttle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Space requests as closely as the test wants to wait.

    The interval a session runs at is a second, which is Discogs's cap rather
    than anything these tests are about.
    """
    monkeypatch.setattr(discogs, "_MIN_REQUEST_INTERVAL_S", 0.0)


def _release() -> Release:
    tracks = (
        Track("A1", 1, "Speak to Me", 67000),
        Track("A2", 2, "Breathe (In the Air)", 163000),
        Track("A3", 3, "On the Run", 216000),
        Track("B1", 4, "Money", 382000),
    )
    return Release(
        discogs_id=123456,
        title="The Dark Side of the Moon",
        artist="Pink Floyd",
        tracks=tracks,
    )


# -- what Discogs's documents mean ---------------------------------------------


def test_primary_artist_strips_discogs_disambiguation_suffix() -> None:
    assert _primary_artist({"artists": [{"name": "Couch (15)"}]}) == "Couch"


def test_primary_artist_keeps_non_numeric_parentheticals() -> None:
    release = {"artists": [{"name": "Sunny Day (Real Estate)"}]}

    assert _primary_artist(release) == "Sunny Day (Real Estate)"


def test_vinyl_is_told_from_cd_by_the_listed_formats() -> None:
    assert _formats_are_vinyl([{"name": "Vinyl", "descriptions": ["LP", "Album"]}])
    assert not _formats_are_vinyl([{"name": "CD", "descriptions": ["Album"]}])
    assert not _formats_are_vinyl(None)


# -- a Discogs to fetch from ---------------------------------------------------


def _listed(release_id: int, *, format_name: str = "Vinyl") -> dict[str, Any]:
    """One entry of a collection listing, as Discogs describes it."""
    return {"basic_information": {"id": release_id, "formats": [{"name": format_name}]}}


def _document(release_id: int, title: str) -> dict[str, Any]:
    """One release document, as Discogs serves it."""
    return {
        "id": release_id,
        "title": title,
        "artists": [{"name": "Artist"}],
        "tracklist": [{"position": "A1", "title": "One", "duration": "3:20"}],
        "images": [],
        "formats": [{"name": "Vinyl"}],
    }


class FakeDiscogs:
    """Discogs answering out of the collections and releases a test set."""

    def __init__(
        self,
        *,
        collections: dict[str, list[dict[str, Any]]],
        releases: dict[int, dict[str, Any]] | None = None,
        identity: str = "tomer",
        per_page: int = 100,
    ):
        self._collections = collections
        self._releases = releases or {}
        self._identity = identity
        self._per_page = per_page
        self.paths: list[str] = []
        self.tokens: list[str] = []

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.answer))

    @property
    def releases_fetched(self) -> list[int]:
        return [
            int(path.removeprefix("/releases/"))
            for path in self.paths
            if path.startswith("/releases/")
        ]

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.paths.append(path)
        self.tokens.append(request.headers.get("Authorization", ""))
        if path == "/oauth/identity":
            return httpx2.Response(200, json={"username": self._identity})
        if path.startswith("/releases/"):
            return httpx2.Response(
                200, json=self._releases[int(path.removeprefix("/releases/"))]
            )
        username = path.removeprefix("/users/").split("/")[0]
        return httpx2.Response(200, json=self._page(username, request.url))

    def _page(self, username: str, url: httpx2.URL) -> dict[str, Any]:
        listing = self._collections[username]
        if url.params.get("sort") == "added":
            listing = list(reversed(listing))
        page = int(url.params.get("page", 1))
        start = (page - 1) * self._per_page
        return {
            "pagination": {
                "page": page,
                "pages": max(1, -(-len(listing) // self._per_page)),
            },
            "releases": listing[start : start + self._per_page],
        }


async def test_fetch_merges_multiple_collections_and_keeps_shared_releases_once() -> (
    None
):
    fake = FakeDiscogs(
        collections={
            "tomer": [_listed(1), _listed(2)],
            "partner": [_listed(1), _listed(3)],
        },
        releases={
            1: _document(1, "Shared Album"),
            2: _document(2, "Tomer Only"),
            3: _document(3, "Partner Only"),
        },
    )

    releases = await fetch_collection(
        DiscogsConfig(usernames=["tomer", "partner"]), "token", client=fake.client()
    )

    assert [r.discogs_id for r in releases] == [1, 2, 3]
    assert fake.releases_fetched == [1, 2, 3]


async def test_fetch_pages_through_a_collection_larger_than_one_page() -> None:
    listing = [_listed(i) for i in range(1, 6)]
    fake = FakeDiscogs(
        collections={"tomer": listing},
        releases={i: _document(i, f"Album {i}") for i in range(1, 6)},
        per_page=2,
    )

    releases = await fetch_collection(DiscogsConfig(), "token", client=fake.client())

    assert [r.discogs_id for r in releases] == [1, 2, 3, 4, 5]


async def test_fetch_asks_who_the_token_belongs_to_when_none_is_configured() -> None:
    fake = FakeDiscogs(collections={"tomer": []}, identity="tomer")

    await fetch_collection(DiscogsConfig(), "token", client=fake.client())

    assert fake.paths[0] == "/oauth/identity"


async def test_fetch_skips_a_cd_without_fetching_it() -> None:
    fake = FakeDiscogs(collections={"tomer": [_listed(2, format_name="CD")]})

    releases = await fetch_collection(DiscogsConfig(), "token", client=fake.client())

    assert releases == []
    assert fake.releases_fetched == []


async def test_the_token_goes_in_a_header_and_never_in_the_url() -> None:
    fake = FakeDiscogs(collections={"tomer": []})

    await fetch_collection(DiscogsConfig(), "s3cret", client=fake.client())

    assert set(fake.tokens) == {"Discogs token=s3cret"}
    assert not any("s3cret" in path for path in fake.paths)


# -- the targeted pass, for a record bought since startup -----------------------


async def test_additions_fetch_returns_only_releases_not_already_known() -> None:
    bought_today = 2
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1), _listed(bought_today)]},
        releases={bought_today: _document(bought_today, "Bought Today")},
    )

    releases = await fetch_new_releases(
        DiscogsConfig(), "token", known_ids={1}, client=fake.client()
    )

    assert [r.discogs_id for r in releases] == [bought_today]
    assert fake.releases_fetched == [bought_today]


async def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it() -> None:
    fake = FakeDiscogs(collections={"tomer": [_listed(2, format_name="CD")]})

    releases = await fetch_new_releases(
        DiscogsConfig(), "token", known_ids={1}, client=fake.client()
    )

    assert releases == []
    assert fake.releases_fetched == []


async def test_additions_fetch_reads_one_page_of_a_long_collection() -> None:
    listing = [_listed(i) for i in range(1, 6)]
    fake = FakeDiscogs(
        collections={"tomer": listing},
        releases={5: _document(5, "Bought Today")},
        per_page=2,
    )

    releases = await fetch_new_releases(
        DiscogsConfig(), "token", known_ids={1, 2, 3, 4}, client=fake.client()
    )

    # Newest first, so the addition is on the first page and the rest of the
    # collection is never listed.
    assert [r.discogs_id for r in releases] == [5]
    assert fake.paths.count("/users/tomer/collection/folders/0/releases") == 1


# -- the rate limit ------------------------------------------------------------


async def test_requests_are_spaced_to_stay_inside_the_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    monkeypatch.setattr(discogs, "_MIN_REQUEST_INTERVAL_S", 0.05)
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1), _listed(2)]},
        releases={1: _document(1, "One"), 2: _document(2, "Two")},
    )

    started = time.monotonic()
    await fetch_collection(
        DiscogsConfig(usernames=["tomer"]), "token", client=fake.client()
    )

    # Three requests: the listing and one per release, spaced after the first.
    assert time.monotonic() - started >= 0.1


async def test_a_rate_limited_request_is_made_again_after_the_wait() -> None:
    fake = FakeDiscogs(collections={"tomer": []})
    answers = [httpx2.Response(429, headers={"Retry-After": "0"})]

    def _refuse_once(request: httpx2.Request) -> httpx2.Response:
        return answers.pop() if answers else fake.answer(request)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_refuse_once))
    releases = await fetch_collection(
        DiscogsConfig(usernames=["tomer"]), "token", client=client
    )

    assert releases == []
    assert fake.paths == ["/users/tomer/collection/folders/0/releases"]


async def test_a_pass_gives_up_on_a_request_that_keeps_being_refused() -> None:
    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, headers={"Retry-After": "0"})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(httpx2.HTTPError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]), "token", client=client
        )


async def test_the_last_refusal_is_raised_instead_of_being_waited_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wait buys a slot for another request, and after the last one there
    is no other request to make."""
    waits = 0

    def _no_wait(response: httpx2.Response) -> float:
        nonlocal waits
        waits += 1
        return 0.0

    monkeypatch.setattr(discogs, "_retry_after_s", _no_wait)

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(httpx2.HTTPStatusError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]), "token", client=client
        )

    assert waits == discogs._MAX_RATE_LIMIT_WAITS


async def test_an_error_from_discogs_reaches_the_caller() -> None:
    def _fail(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_fail))

    with pytest.raises(httpx2.HTTPStatusError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]), "token", client=client
        )


# -- a document this cannot read -----------------------------------------------


def _answering(payload: dict[str, Any]) -> httpx2.AsyncClient:
    """A Discogs answering every request with one document."""
    return httpx2.AsyncClient(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(200, json=payload)
        )
    )


async def test_a_page_that_lists_no_releases_at_all_is_an_error() -> None:
    """An empty collection is a listing whose releases are an empty list.

    A page without the field is a Discogs that answered something else, and
    reading it as an empty collection saves that over the cache and swaps it
    in as a successful pass.
    """
    with pytest.raises(discogs.UnexpectedPayload):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=_answering({"message": "You are not authorized"}),
        )


async def test_a_listed_release_without_an_id_is_an_error() -> None:
    listing: dict[str, Any] = {
        "pagination": {"pages": 1},
        "releases": [{"basic_information": {}}],
    }

    with pytest.raises(discogs.UnexpectedPayload):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]), "token", client=_answering(listing)
        )


# -- the cache -----------------------------------------------------------------


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=["tomer"])

    assert load_cache(path, ttl_hours=24.0, usernames=["tomer"]) is not None
    assert load_cache(path, ttl_hours=24.0, usernames=["tomer", "partner"]) is None


def _unreachable_discogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the live fetch as unreachable; returns the list of attempts made."""
    attempts: list[str] = []

    async def _fail(config: DiscogsConfig, token: str, **kwargs: Any) -> list[Release]:
        attempts.append(token)
        raise ConnectionError("discogs is down")

    monkeypatch.setattr(discogs, "fetch_collection", _fail)
    return attempts


async def test_expired_cache_is_used_when_discogs_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=[])
    attempts = _unreachable_discogs(monkeypatch)

    collection = await load_or_fetch_collection(
        DiscogsConfig(cache_path=path, cache_ttl_hours=0.0), "token"
    )

    assert attempts == ["token"]  # the cache really had expired
    assert [r.discogs_id for r in collection] == [_release().discogs_id]


async def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _unreachable_discogs(monkeypatch)

    with pytest.raises(ConnectionError):
        await load_or_fetch_collection(
            DiscogsConfig(cache_path=tmp_path / "missing.json"), "token"
        )


async def test_an_unwritable_cache_does_not_stop_a_fetched_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def _fetch(config: DiscogsConfig, token: str, **kwargs: Any) -> list[Release]:
        return [_release()]

    monkeypatch.setattr(discogs, "fetch_collection", _fetch)

    def _die(path: Path, payload: Any, **kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(discogs, "write_json", _die)

    collection = await load_or_fetch_collection(
        DiscogsConfig(cache_path=tmp_path / "cache.json"), "token"
    )

    assert [r.discogs_id for r in collection] == [_release().discogs_id]
