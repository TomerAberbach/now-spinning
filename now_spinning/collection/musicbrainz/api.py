from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx2

from ... import __version__
from ...config import MusicBrainzConfig
from ...files import as_object
from ...http import OwnedClient
from ..pacing import Pacer, RateLimit
from ..source import WorkSourceUnavailable

_BASE_URL = "https://musicbrainz.org/ws/2"

# MusicBrainz names the caller in the User-Agent in this form, and throttles
# an agent it cannot contact (the rate limiting page, linked below).
_USER_AGENT = (
    f"NowSpinning/{__version__} ( https://github.com/TomerAberbach/now-spinning )"
)

_SERVICE_UNAVAILABLE = 503

# MusicBrainz allows one request a second per address and answers 503 past
# it, with no Retry-After worth reading. A refusal means every request is
# declined until the rate drops, and under load it refuses a request spaced
# well inside the limit several times running, so each wait doubles the last
# rather than trying again at the same cadence.
# https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
RATE_LIMIT = RateLimit(
    min_request_interval_s=1.0, max_waits=5, default_retry_after_s=5.0
)

# The most a search serves on one page.
PAGE_SIZE = 100
# Enough releases to hold every pressing of one album.
RELEASE_PAGE_SIZE = 25
# The artist a credit names ranks first, and a few more catch a namesake.
ARTIST_PAGE_SIZE = 3


class MusicBrainzApi:
    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        client: httpx2.AsyncClient | None = None,
        pacer: Pacer | None = None,
    ):
        self._pacer = pacer or Pacer(RATE_LIMIT)
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)

    async def aclose(self) -> None:
        await self._http.aclose()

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
        waits = 0
        while True:
            await self._pacer.wait_for_a_slot()
            response = await self._http.client.get(
                f"{_BASE_URL}{path}",
                params={**(params or {}), "fmt": "json"},
                headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            )
            if response.status_code == _SERVICE_UNAVAILABLE:
                if waits < self._pacer.rate_limit.max_waits:
                    await asyncio.sleep(self._retry_after_s(response, waits))
                    waits += 1
                    continue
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


@asynccontextmanager
async def opened(
    config: MusicBrainzConfig,
    client: httpx2.AsyncClient | None,
    pacer: Pacer | None = None,
) -> AsyncGenerator[MusicBrainzApi]:
    api = MusicBrainzApi(config, client=client, pacer=pacer)
    try:
        yield api
    finally:
        await api.aclose()
