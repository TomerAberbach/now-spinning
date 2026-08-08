"""Fetching the collection from Discogs, and caching what came back."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest

import now_spinning.collection.discogs as discogs
from now_spinning.collection.discogs import (
    RateLimit,
    fetch_collection,
    fetch_new_releases,
    load_cache,
    load_or_fetch_collection,
    save_cache,
)
from now_spinning.collection.release import Release, Track
from now_spinning.config import DiscogsConfig

NO_THROTTLE = RateLimit(min_request_interval_s=0.0)
"""Space requests as closely as a test is willing to wait.

The interval a session runs at is a second, which is Discogs's cap rather
than anything these tests are about.
"""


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
        masters: dict[int, dict[str, Any]] | None = None,
        identity: str = "tomer",
        per_page: int = 100,
    ):
        self._collections = collections
        self._releases = releases or {}
        self._masters = masters or {}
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
        if path.startswith("/masters/"):
            return httpx2.Response(
                200, json=self._masters[int(path.removeprefix("/masters/"))]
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


async def _fetch(fake: FakeDiscogs) -> list[Release]:
    """Fetch one collection out of the fake, as closely spaced as a test will
    wait for."""
    return await fetch_collection(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )


# -- what Discogs's documents mean ---------------------------------------------


@pytest.mark.parametrize(
    "listed,artist",
    [
        # Discogs disambiguates a repeated name with a number, which is its
        # bookkeeping rather than part of the name.
        ("Couch (15)", "Couch"),
        ("Sunny Day (Real Estate)", "Sunny Day (Real Estate)"),
    ],
    ids=["numbered", "parenthetical"],
)
async def test_the_artist_is_taken_from_the_document_without_its_suffix(
    listed: str, artist: str
) -> None:
    document = _document(1, "Album") | {"artists": [{"name": listed}]}
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    releases = await _fetch(fake)

    assert [release.artist for release in releases] == [artist]


async def test_how_discogs_files_the_record_comes_back_with_it() -> None:
    document = _document(1, "Album") | {
        "genres": ["Rock"],
        "styles": ["Post-Punk", " New Wave "],
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert release.genres == ("Rock",)
    assert release.styles == ("Post-Punk", "New Wave")


async def test_a_release_filed_under_nothing_comes_back_with_nothing() -> None:
    """Discogs leaves both out on a release nobody has filed, which is
    common on classical pressings."""
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1)]}, releases={1: _document(1, "Album")}
    )

    (release,) = await _fetch(fake)

    assert release.genres == ()
    assert release.styles == ()


async def test_when_a_record_was_shelved_comes_from_the_listing_in_utc() -> None:
    """Discogs answers in the offset its owner was in, and two of those sort
    by their digits rather than by their moments."""
    listed = _listed(1) | {"date_added": "2025-12-31T09:54:39-08:00"}
    fake = FakeDiscogs(
        collections={"tomer": [listed]}, releases={1: _document(1, "Album")}
    )

    (release,) = await _fetch(fake)

    assert release.date_added == "2025-12-31T17:54:39+00:00"


@pytest.mark.parametrize(
    ("listed", "rating"),
    [(4, 4), (0, None), ("great", None)],
    ids=["rated", "unrated", "unreadable"],
)
async def test_an_unrated_record_is_rated_nothing_rather_than_zero(
    listed: Any, rating: int | None
) -> None:
    """Zero is Discogs's answer for a record nobody rated, and it would rank
    below every real rating rather than beside them."""
    entry = _listed(1) | {"rating": listed}
    fake = FakeDiscogs(
        collections={"tomer": [entry]}, releases={1: _document(1, "Album")}
    )

    (release,) = await _fetch(fake)

    assert release.rating == rating


async def test_a_cd_pressing_of_the_same_album_is_left_out() -> None:
    """A CD ties the fuzzy match, and its tracklist is sideless and often
    duration-less, so the timing model would lack what it depends on."""
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1), _listed(2, format_name="CD")]},
        releases={1: _document(1, "Vinyl one"), 2: _document(2, "The CD")},
    )

    releases = await _fetch(fake)

    assert [release.title for release in releases] == ["Vinyl one"]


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
        DiscogsConfig(usernames=["tomer", "partner"]),
        "token",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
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

    releases = await fetch_collection(
        DiscogsConfig(),
        "token",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

    assert [r.discogs_id for r in releases] == [1, 2, 3, 4, 5]


async def test_fetch_asks_who_the_token_belongs_to_when_none_is_configured() -> None:
    fake = FakeDiscogs(collections={"tomer": []}, identity="tomer")

    await fetch_collection(
        DiscogsConfig(),
        "token",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

    assert fake.paths[0] == "/oauth/identity"


async def test_fetch_skips_a_cd_without_fetching_it() -> None:
    fake = FakeDiscogs(collections={"tomer": [_listed(2, format_name="CD")]})

    releases = await fetch_collection(
        DiscogsConfig(),
        "token",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

    assert releases == []
    assert fake.releases_fetched == []


async def test_the_token_goes_in_a_header_and_never_in_the_url() -> None:
    fake = FakeDiscogs(collections={"tomer": []})

    await fetch_collection(
        DiscogsConfig(),
        "s3cret",
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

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
        DiscogsConfig(),
        "token",
        known_ids={1},
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

    assert [r.discogs_id for r in releases] == [bought_today]
    assert fake.releases_fetched == [bought_today]


async def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it() -> None:
    fake = FakeDiscogs(collections={"tomer": [_listed(2, format_name="CD")]})

    releases = await fetch_new_releases(
        DiscogsConfig(),
        "token",
        known_ids={1},
        client=fake.client(),
        rate_limit=NO_THROTTLE,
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
        DiscogsConfig(),
        "token",
        known_ids={1, 2, 3, 4},
        client=fake.client(),
        rate_limit=NO_THROTTLE,
    )

    # Newest first, so the addition is on the first page and the rest of the
    # collection is never listed.
    assert [r.discogs_id for r in releases] == [5]
    assert fake.paths.count("/users/tomer/collection/folders/0/releases") == 1


# -- the rate limit ------------------------------------------------------------


async def test_requests_are_spaced_to_stay_inside_the_rate_limit() -> None:
    import time

    fake = FakeDiscogs(
        collections={"tomer": [_listed(1), _listed(2)]},
        releases={1: _document(1, "One"), 2: _document(2, "Two")},
    )

    started = time.monotonic()
    await fetch_collection(
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=fake.client(),
        rate_limit=RateLimit(min_request_interval_s=0.05),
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
        DiscogsConfig(usernames=["tomer"]),
        "token",
        client=client,
        rate_limit=NO_THROTTLE,
    )

    assert releases == []
    assert fake.paths == ["/users/tomer/collection/folders/0/releases"]


async def test_a_pass_gives_up_on_a_request_that_keeps_being_refused() -> None:
    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(429, headers={"Retry-After": "0"})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(httpx2.HTTPError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=client,
            rate_limit=NO_THROTTLE,
        )


async def test_the_last_refusal_is_raised_instead_of_being_waited_out() -> None:
    """The wait buys a slot for another request, and after the last one there
    is no other request to make."""
    refusals = 0

    def _always_refuse(request: httpx2.Request) -> httpx2.Response:
        nonlocal refusals
        refusals += 1
        # No Retry-After, so the wait is the configured default.
        return httpx2.Response(429)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_always_refuse))

    with pytest.raises(httpx2.HTTPStatusError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=client,
            rate_limit=RateLimit(
                min_request_interval_s=0.0, max_waits=2, default_retry_after_s=0.0
            ),
        )

    # Two waits buy two more requests, and the third refusal is raised rather
    # than waited out.
    assert refusals == 3


async def test_an_error_from_discogs_reaches_the_caller() -> None:
    def _fail(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_fail))

    with pytest.raises(httpx2.HTTPStatusError):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=client,
            rate_limit=NO_THROTTLE,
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
            rate_limit=NO_THROTTLE,
        )


async def test_a_listed_release_without_an_id_is_an_error() -> None:
    listing: dict[str, Any] = {
        "pagination": {"pages": 1},
        "releases": [{"basic_information": {}}],
    }

    with pytest.raises(discogs.UnexpectedPayload):
        await fetch_collection(
            DiscogsConfig(usernames=["tomer"]),
            "token",
            client=_answering(listing),
            rate_limit=NO_THROTTLE,
        )


# -- the cache -----------------------------------------------------------------


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=["tomer"])

    assert load_cache(path, ttl_hours=24.0, usernames=["tomer"]) is not None
    assert load_cache(path, ttl_hours=24.0, usernames=["tomer", "partner"]) is None


def test_a_cached_release_comes_back_filed_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    filed = replace(_release(), genres=("Rock",), styles=("Prog Rock",))
    save_cache(path, [filed], usernames=[])

    cached = load_cache(path, ttl_hours=24.0, usernames=[])

    assert cached == [filed]


def test_a_cache_written_before_records_were_filed_still_loads(
    tmp_path: Path,
) -> None:
    """An upgrade must not throw a whole collection away and fetch it again,
    which is a request per release."""
    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=[])
    payload = json.loads(path.read_text(encoding="utf-8"))
    for release in payload["releases"]:
        del release["genres"], release["styles"]
    path.write_text(json.dumps(payload), encoding="utf-8")

    cached = load_cache(path, ttl_hours=24.0, usernames=[])

    assert cached == [_release()]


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
        DiscogsConfig(cache_path=path, cache_ttl_hours=0.0),
        "token",
        rate_limit=NO_THROTTLE,
    )

    assert attempts == ["token"]  # the cache really had expired
    assert [r.discogs_id for r in collection] == [_release().discogs_id]


async def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _unreachable_discogs(monkeypatch)

    with pytest.raises(ConnectionError):
        await load_or_fetch_collection(
            DiscogsConfig(cache_path=tmp_path / "missing.json"),
            "token",
            rate_limit=NO_THROTTLE,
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
        DiscogsConfig(cache_path=tmp_path / "cache.json"),
        "token",
        rate_limit=NO_THROTTLE,
    )

    assert [r.discogs_id for r in collection] == [_release().discogs_id]


# -- where and when a record was made ------------------------------------------


async def test_the_year_a_pressing_was_made_comes_back_with_it() -> None:
    document = _document(1, "Album") | {"year": 1978, "country": "US"}
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert (release.year, release.country) == (1978, "US")


async def test_a_reissue_carries_the_year_the_recording_came_out() -> None:
    """`year` on a release is the pressing's. Half a shelf of reissues dates
    from the last ten years whatever is on them, so the master is asked."""
    document = _document(1, "Album") | {"year": 2023, "master_id": 55}
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1956}},
    )

    (release,) = await _fetch(fake)

    assert (release.original_year, release.year) == (1956, 2023)


async def test_an_original_pressing_carries_no_second_year() -> None:
    """A master dated the same year as the pressing in front of it says
    nothing the pressing year did not."""
    document = _document(1, "Album") | {"year": 1977, "master_id": 55}
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1977}},
    )

    (release,) = await _fetch(fake)

    assert release.original_year is None


async def test_a_release_belonging_to_no_master_is_not_asked_about_one() -> None:
    fake = FakeDiscogs(
        collections={"tomer": [_listed(1)]}, releases={1: _document(1, "Album")}
    )

    (release,) = await _fetch(fake)

    assert release.original_year is None
    assert not [path for path in fake.paths if path.startswith("/masters/")]


async def test_the_plant_and_the_studio_come_back_with_the_record() -> None:
    document = _document(1, "Album") | {
        "companies": [
            {
                "id": 7,
                "name": "United Record Pressing",
                "entity_type_name": "Pressed By",
            },
            {"id": 9, "name": "Sound City", "entity_type_name": "Recorded At"},
        ]
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert [c.name for c in release.made_by("Pressed By")] == ["United Record Pressing"]
    assert [c.name for c in release.made_by("Recorded At")] == ["Sound City"]


async def test_someone_credited_for_several_things_is_credited_once_each() -> None:
    """Discogs joins a person's roles with commas, and a question about who
    played bass should not have to scan a string for it."""
    document = _document(1, "Album") | {
        "extraartists": [{"name": "Paul McCartney", "role": "Bass, Vocals"}]
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert [(c.name, c.role) for c in release.credits] == [
        ("Paul McCartney", "Bass"),
        ("Paul McCartney", "Vocals"),
    ]


async def test_a_player_the_sleeve_does_not_name_is_marked_as_uncredited() -> None:
    document = _document(1, "Album") | {
        "extraartists": [{"name": "George Martin", "role": "Organ [Uncredited]"}]
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert [(c.role, c.uncredited) for c in release.credits] == [("Organ", True)]


async def test_a_track_carries_the_people_credited_on_it_alone() -> None:
    document = _document(1, "Album") | {
        "tracklist": [
            {
                "position": "A1",
                "title": "One",
                "duration": "3:20",
                "extraartists": [{"name": "Billy Preston", "role": "Organ"}],
            }
        ]
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert [(c.name, c.role) for c in release.tracks[0].credits] == [
        ("Billy Preston", "Organ")
    ]


async def test_a_credited_name_loses_its_same_name_suffix_like_an_artist() -> None:
    """It is Discogs bookkeeping, and a fact naming "Mick Jones (2)" puts it
    on a panel someone reads."""
    document = _document(1, "Album") | {
        "extraartists": [{"name": "Mick Jones (2)", "role": "Guitar"}]
    }
    fake = FakeDiscogs(collections={"tomer": [_listed(1)]}, releases={1: document})

    (release,) = await _fetch(fake)

    assert [c.name for c in release.credits] == ["Mick Jones"]
