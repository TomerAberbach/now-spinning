from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx2

from now_spinning.collection.musicbrainz import RateLimit

NO_THROTTLE = RateLimit(min_request_interval_s=0.0, default_retry_after_s=0.0)
"""Space requests as closely as a test is willing to wait.

The interval a session runs at is a second, which is MusicBrainz's cap
rather than anything these tests are about.
"""


def work_document(
    work_id: str,
    title: str,
    *,
    aliases: tuple[str, ...] = (),
    composer: tuple[str, str] | None = None,
    role: str = "composer",
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "id": work_id,
        "title": title,
        "aliases": [{"name": alias, "locale": "en"} for alias in aliases],
        "relations": [{"type": "performance", "recording": {"id": "r"}}],
    }
    if composer is not None:
        artist_id, name = composer
        document["relations"].append(
            {"type": role, "artist": {"id": artist_id, "name": name}}
        )
    return document


def artist_document(
    artist_id: str, name: str, *, aliases: tuple[str, ...] = ()
) -> dict[str, Any]:
    return {
        "id": artist_id,
        "name": name,
        "sort-name": name,
        "aliases": [{"name": alias} for alias in aliases],
    }


def release_document(
    release_id: str,
    title: str,
    *,
    fmt: str = '12" Vinyl',
    tracks: tuple[tuple[str, int | None], ...] = (),
) -> dict[str, Any]:
    return {
        "id": release_id,
        "title": title,
        "track-count": len(tracks),
        "media": [
            {
                "format": fmt,
                "track-count": len(tracks),
                "tracks": [
                    {
                        "title": track_title,
                        "length": length,
                        "recording": {"length": length},
                    }
                    for track_title, length in tracks
                ],
            }
        ],
    }


class FakeMusicBrainz:
    """Answers a work search with every work document whose title or alias
    contains the phrase searched for, a release search with every release
    document whose title contains it, and a lookup by id."""

    def __init__(
        self,
        *,
        works: list[dict[str, Any]] | None = None,
        artists: dict[str, dict[str, Any]] | None = None,
        releases: list[dict[str, Any]] | None = None,
        count: int | None = None,
    ):
        self._works = works or []
        self._artists = artists or {}
        self._releases = releases or []
        self._count = count
        self.paths: list[str] = []
        self.queries: list[str] = []
        self.user_agents: list[str] = []

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.answer))

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        url = urlparse(str(request.url))
        self.paths.append(url.path)
        self.user_agents.append(request.headers.get("User-Agent", ""))
        params = parse_qs(url.query)
        if url.path == "/ws/2/work":
            query = params["query"][0]
            self.queries.append(query)
            phrase = query.split('"')[1].lower()
            works = [
                document
                for document in self._works
                if phrase in document["title"].lower()
                or any(phrase in alias["name"].lower() for alias in document["aliases"])
            ]
            count = len(works) if self._count is None else self._count
            return httpx2.Response(200, json={"count": count, "works": works})
        if url.path == "/ws/2/release":
            query = params["query"][0]
            self.queries.append(query)
            phrase = query.split('"')[1].lower()
            releases = [
                {key: value for key, value in document.items() if key != "media"}
                | {
                    "media": [
                        {k: v for k, v in m.items() if k != "tracks"}
                        for m in document["media"]
                    ]
                }
                for document in self._releases
                if phrase in document["title"].lower()
            ]
            return httpx2.Response(
                200, json={"count": len(releases), "releases": releases}
            )
        if url.path.startswith("/ws/2/release/"):
            release_id = url.path.rsplit("/", 1)[1]
            for document in self._releases:
                if document["id"] == release_id:
                    return httpx2.Response(200, json=document)
            return httpx2.Response(404, json={"error": "Not Found"})
        if url.path == "/ws/2/artist":
            query = params["query"][0]
            self.queries.append(query)
            phrase = query.split('"')[1].lower()
            artists = [
                document
                for document in self._artists.values()
                if phrase == document["name"].lower()
                or any(phrase == alias["name"].lower() for alias in document["aliases"])
            ]
            return httpx2.Response(
                200, json={"count": len(artists), "artists": artists}
            )
        return httpx2.Response(404, json={"error": "Not Found"})


def unavailable_once(fake: FakeMusicBrainz) -> httpx2.AsyncClient:
    refusals = [httpx2.Response(503, headers={"Retry-After": "0"})]

    def _refuse_once(request: httpx2.Request) -> httpx2.Response:
        return refusals.pop() if refusals else fake.answer(request)

    return httpx2.AsyncClient(transport=httpx2.MockTransport(_refuse_once))
