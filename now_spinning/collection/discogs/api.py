from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

import httpx2

from ...config import DiscogsConfig, WrongSecret
from ...files import as_object
from ...http import open_client, rate_limited, transient
from ..pacing import Pacer, RateLimit

__all__ = ["DiscogsApi", "Gone"]


class DiscogsApi:
    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        pacer: Pacer,
    ):
        self._pacer = pacer
        # A header rather than the query string Discogs also accepts, so nothing
        # that logs a URL logs the token.
        self._headers = {"Authorization": f"Discogs token={token}"}
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def identity(self) -> str:
        return cast("str", (await self.get("/oauth/identity"))["username"])

    async def master(self, master_id: int) -> dict[str, Any]:
        return await self.get(f"/masters/{master_id}")

    async def release(self, release_id: int) -> dict[str, Any]:
        return await self.get(f"/releases/{release_id}")

    async def label(self, company_id: int) -> dict[str, Any]:
        """Discogs files plants and studios as labels.

        Only a rate limit is waited out, because a place lookup has a deadline
        and is made again for a later side.
        """
        return await self.get(f"/labels/{company_id}", waited_out=rate_limited)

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
        self,
        path: str,
        *,
        params: dict[str, str | int] | None = None,
        waited_out: Callable[[int], bool] = transient,
    ) -> dict[str, Any]:
        response = await self._pacer.send(
            lambda: self._client.get(
                f"{_BASE_URL}{path}", params=params, headers=self._headers
            ),
            waited_out=waited_out,
        )
        if response.status_code in _GONE:
            raise Gone(response.status_code)
        if response.status_code == _UNAUTHORIZED:
            raise WrongSecret("Discogs refused DISCOGS_TOKEN. Set it in .env")
        response.raise_for_status()
        return as_object(response.json())


class Gone(Exception):
    """What Discogs answers for a release merged into another or deleted, or
    a page it no longer serves."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


RATE_LIMIT = RateLimit(
    min_request_interval_s=1.0, max_waits=4, first_wait_s=5.0, window_s=60.0
)
"""Discogs allows 60 requests a minute per token over a sliding window and answers 429
past it, which it asks a client to wait out before sending any more.
https://www.discogs.com/developers#page:home,header:home-rate-limiting"""

_PER_PAGE = 100
"""The most Discogs serves on one page."""

_BASE_URL = "https://api.discogs.com"

_UNAUTHORIZED = 401

_GONE = (404, 410)
