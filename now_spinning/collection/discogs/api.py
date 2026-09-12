from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, cast

import httpx2

from ...config import DiscogsConfig
from ...files import as_object
from ...http import OwnedClient

_BASE_URL = "https://api.discogs.com"

_TOO_MANY_REQUESTS = 429


@dataclass(frozen=True)
class RateLimit:
    # Discogs allows 60 requests a minute per token over a sliding window and
    # answers 429 past it.
    min_request_interval_s: float = 1.0
    # A rate limit clears in under a minute, so a request still refused after
    # two waits is not rate limited.
    max_waits: int = 2
    default_retry_after_s: float = 60.0


# The most Discogs serves on one page.
_PER_PAGE = 100


class DiscogsApi:
    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._rate_limit = rate_limit or RateLimit()
        # A header rather than the query string Discogs also accepts, so nothing
        # that logs a URL logs the token.
        self._headers = {"Authorization": f"Discogs token={token}"}
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)
        self._next_request_at = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def identity(self) -> str:
        return cast("str", (await self.get("/oauth/identity"))["username"])

    async def master(self, master_id: int) -> dict[str, Any]:
        return await self.get(f"/masters/{master_id}")

    async def release(self, release_id: int) -> dict[str, Any]:
        return await self.get(f"/releases/{release_id}")

    async def label(self, company_id: int) -> dict[str, Any]:
        """Discogs files plants and studios as labels."""
        return await self.get(f"/labels/{company_id}")

    async def collection_page(
        self, username: str, *, page: int, newest_first: bool
    ) -> dict[str, Any]:
        params: dict[str, str | int] = {"per_page": _PER_PAGE, "page": page}
        if newest_first:
            params |= {"sort": "added", "sort_order": "desc"}
        return await self.get(
            f"/users/{username}/collection/folders/0/releases", params=params
        )

    async def get(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> dict[str, Any]:
        waits = 0
        while True:
            await self._wait_for_a_slot()
            response = await self._http.client.get(
                f"{_BASE_URL}{path}", params=params, headers=self._headers
            )
            if (
                response.status_code == _TOO_MANY_REQUESTS
                and waits < self._rate_limit.max_waits
            ):
                waits += 1
                await asyncio.sleep(self._retry_after_s(response))
                continue
            response.raise_for_status()
            return as_object(response.json())

    async def _wait_for_a_slot(self) -> None:
        now = time.monotonic()
        if now < self._next_request_at:
            await asyncio.sleep(self._next_request_at - now)
        self._next_request_at = (
            time.monotonic() + self._rate_limit.min_request_interval_s
        )

    def _retry_after_s(self, response: httpx2.Response) -> float:
        default = self._rate_limit.default_retry_after_s
        header = response.headers.get("Retry-After")
        try:
            return float(header) if header else default
        except ValueError:
            # Retry-After may also be a date, which is worth no parser here.
            return default


@asynccontextmanager
async def opened(
    config: DiscogsConfig,
    token: str,
    client: httpx2.AsyncClient | None,
    rate_limit: RateLimit | None = None,
) -> AsyncGenerator[DiscogsApi]:
    api = DiscogsApi(config, token, client=client, rate_limit=rate_limit)
    try:
        yield api
    finally:
        await api.aclose()
