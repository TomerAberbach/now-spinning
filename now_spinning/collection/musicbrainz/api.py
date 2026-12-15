from __future__ import annotations

from typing import Any

import httpx2

from ...config import MusicBrainzConfig
from ...files import as_object
from ...http import open_client
from ..pacing import Pacer, RateLimit
from ..source import WorkSourceUnavailable


class MusicBrainzApi:
    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        pacer: Pacer,
    ):
        self._pacer = pacer
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search_works(self, query: str) -> dict[str, Any]:
        return await self.get("/work", params={"query": query, "limit": PAGE_SIZE})

    async def search_artists(self, query: str) -> dict[str, Any]:
        return await self.get(
            "/artist", params={"query": query, "limit": ARTIST_PAGE_SIZE}
        )

    async def search_releases(self, query: str) -> dict[str, Any]:
        return await self.get(
            "/release", params={"query": query, "limit": RELEASE_PAGE_SIZE}
        )

    async def release(self, release_id: str) -> dict[str, Any]:
        return await self.get(f"/release/{release_id}", params={"inc": "recordings"})

    async def get(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> dict[str, Any]:
        response = await self._send(path, params=params)
        response.raise_for_status()
        return as_object(response.json())

    async def _send(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> httpx2.Response:
        try:
            response = await self._pacer.send(
                lambda: self._client.get(
                    f"{_BASE_URL}{path}",
                    params={**(params or {}), "fmt": "json"},
                    headers={"Accept": "application/json"},
                ),
                waited_out=_UNAVAILABLE.__contains__,
            )
        except httpx2.TransportError as error:
            raise WorkSourceUnavailable(f"unreachable: {path}") from error
        if response.status_code in _UNAVAILABLE:
            raise WorkSourceUnavailable(f"HTTP {response.status_code}: {path}")
        return response


_UNAVAILABLE = frozenset({429, 502, 503, 504})
"""Answers about the service rather than the request. A 500 may be about one query."""

RATE_LIMIT = RateLimit(min_request_interval_s=1.0, max_waits=5, first_wait_s=5.0)
"""MusicBrainz allows one request a second per address and answers 503 past it, with no
Retry-After worth reading. A refusal means every request is declined until the rate
drops, and under load it refuses a request spaced well inside the limit several times
running.
https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting"""

PAGE_SIZE = 100
"""The most a search serves on one page."""

ARTIST_PAGE_SIZE = 3
"""The artist a credit names ranks first, and a few more catch a namesake."""

RELEASE_PAGE_SIZE = 25
"""Enough releases to hold every pressing filed under one title and credit."""

_BASE_URL = "https://musicbrainz.org/ws/2"
