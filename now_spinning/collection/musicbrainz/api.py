from __future__ import annotations

from typing import Any

import httpx2

from ... import __version__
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
        pacer: Pacer | None = None,
    ):
        self._pacer = pacer or Pacer(RATE_LIMIT)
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
        try:
            response = await self._pacer.send(
                lambda: self._client.get(
                    f"{_BASE_URL}{path}",
                    params={**(params or {}), "fmt": "json"},
                    headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
                ),
                refused=_SERVICE_UNAVAILABLE,
                retry_after_s=self._retry_after_s,
            )
        except httpx2.TransportError as error:
            raise WorkSourceUnavailable(f"unreachable: {path}") from error
        if response.status_code == _SERVICE_UNAVAILABLE:
            waits = self._pacer.rate_limit.max_waits
            raise WorkSourceUnavailable(f"refused {waits} times: {path}")
        response.raise_for_status()
        return as_object(response.json())

    def _retry_after_s(self, response: httpx2.Response, waits: int) -> float:
        """The header where the service names a wait longer than the backoff,
        and the backoff otherwise: the default, doubled per wait so far."""
        backoff = self._pacer.rate_limit.default_retry_after_s * 2**waits
        header = response.headers.get("Retry-After")
        try:
            # The service sends 0, which is no wait at all.
            return max(float(header), backoff) if header else backoff
        except ValueError:
            return backoff


RATE_LIMIT = RateLimit(
    min_request_interval_s=1.0, max_waits=5, default_retry_after_s=5.0
)
"""MusicBrainz allows one request a second per address and answers 503 past it, with no
Retry-After worth reading. A refusal means every request is declined until the rate
drops, and under load it refuses a request spaced well inside the limit several times
running, so each wait doubles the last rather than trying again at the same cadence.
https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting"""

PAGE_SIZE = 100
"""The most a search serves on one page."""

ARTIST_PAGE_SIZE = 3
"""The artist a credit names ranks first, and a few more catch a namesake."""

RELEASE_PAGE_SIZE = 25
"""Enough releases to hold every pressing of one album."""

_BASE_URL = "https://musicbrainz.org/ws/2"

_USER_AGENT = (
    f"NowSpinning/{__version__} ( https://github.com/TomerAberbach/now-spinning )"
)
"""MusicBrainz names the caller in the User-Agent in this form, and throttles an agent
it cannot contact (the rate limiting page, linked above)."""

_SERVICE_UNAVAILABLE = 503
