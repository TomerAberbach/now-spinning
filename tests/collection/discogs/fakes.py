import time
from collections.abc import Callable
from typing import Any

import httpx2

from now_spinning.collection.discogs import DiscogsSource, RateLimit
from now_spinning.collection.release import Release
from now_spinning.config import DiscogsConfig

NO_THROTTLE = RateLimit(min_request_interval_s=0.0)
"""Space requests as closely as a test is willing to wait.

The interval a session runs at is a second, which is Discogs's cap rather
than anything these tests are about.
"""


def listing_entry(release_id: int, *, format_name: str = "Vinyl") -> dict[str, Any]:
    return {"basic_information": {"id": release_id, "formats": [{"name": format_name}]}}


def release_document(release_id: int, title: str) -> dict[str, Any]:
    return {
        "id": release_id,
        "title": title,
        "artists": [{"name": "Artist"}],
        "tracklist": [{"position": "A1", "title": "One", "duration": "3:20"}],
        "images": [],
        "formats": [{"name": "Vinyl"}],
    }


class FakeDiscogs:
    def __init__(
        self,
        *,
        collections: dict[str, list[dict[str, Any]]],
        releases: dict[int, dict[str, Any]] | None = None,
        masters: dict[int, dict[str, Any]] | None = None,
        labels: dict[int, dict[str, Any]] | None = None,
        identity: str = "tomer",
        per_page: int = 100,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._clock = clock
        self._collections = collections
        self._releases = releases or {}
        self._masters = masters or {}
        self._labels = labels or {}
        self._identity = identity
        self._per_page = per_page
        self.paths: list[str] = []
        self.tokens: list[str] = []
        self.answered_at: list[float] = []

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
        self.answered_at.append(self._clock())
        if path == "/oauth/identity":
            return httpx2.Response(200, json={"username": self._identity})
        for prefix, documents in (
            ("/releases/", self._releases),
            ("/masters/", self._masters),
            ("/labels/", self._labels),
        ):
            if path.startswith(prefix):
                return _document_or_404(documents.get(int(path.removeprefix(prefix))))
        username = path.removeprefix("/users/").split("/")[0]
        return httpx2.Response(200, json=self._page(username, request.url))

    def _page(self, username: str, url: httpx2.URL) -> dict[str, Any]:
        listing_documents = self._collections[username]
        if url.params.get("sort") == "added":
            listing_documents = list(reversed(listing_documents))
        page = int(url.params.get("page", 1))
        start = (page - 1) * self._per_page
        return {
            "pagination": {
                "page": page,
                "pages": max(1, -(-len(listing_documents) // self._per_page)),
            },
            "releases": listing_documents[start : start + self._per_page],
        }


def _document_or_404(document: dict[str, Any] | None) -> httpx2.Response:
    """What Discogs answers for a page it no longer serves."""
    return httpx2.Response(404 if document is None else 200, json=document or {})


def source_over(
    discogs: FakeDiscogs, config: DiscogsConfig | None = None
) -> DiscogsSource:
    return DiscogsSource(
        config or DiscogsConfig(usernames=["tomer"]),
        "token",
        client=discogs.client(),
        rate_limit=NO_THROTTLE,
    )


async def fetch_all(discogs: FakeDiscogs) -> list[Release]:
    return list(await source_over(discogs).fetch_all())
