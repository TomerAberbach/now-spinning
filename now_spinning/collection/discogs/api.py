from __future__ import annotations

from typing import Any, cast

import httpx2

from ...config import DiscogsConfig
from ...files import as_object
from ...http import open_client
from ..pacing import Pacer, RateLimit

__all__ = ["DiscogsApi", "Gone", "Pacer", "RateLimit"]


class DiscogsApi:
    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        pacer: Pacer | None = None,
    ):
        self._pacer = pacer or Pacer(RATE_LIMIT)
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
        response = await self._pacer.send(
            lambda: self._client.get(
                f"{_BASE_URL}{path}", params=params, headers=self._headers
            ),
            refused=_TOO_MANY_REQUESTS,
            retry_after_s=self._retry_after_s,
        )
        if response.status_code in _GONE:
            raise Gone(response.status_code)
        response.raise_for_status()
        return as_object(response.json())

    def _retry_after_s(self, response: httpx2.Response, _waits: int) -> float:
        default = self._pacer.rate_limit.default_retry_after_s
        header = response.headers.get("Retry-After")
        try:
            return float(header) if header else default
        except ValueError:
            # Retry-After may also be a date, which is worth no parser here.
            return default


class Gone(Exception):
    """What Discogs answers for a release merged into another or deleted, or
    a page it no longer serves."""

    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


RATE_LIMIT = RateLimit(
    min_request_interval_s=1.0, max_waits=2, default_retry_after_s=60.0
)
"""Discogs allows 60 requests a minute per token over a sliding window and answers 429
past it. A rate limit clears in under a minute, so a request still refused after two
waits is not rate limited.
https://www.discogs.com/developers#page:home,header:home-rate-limiting"""

_PER_PAGE = 100
"""The most Discogs serves on one page."""

_BASE_URL = "https://api.discogs.com"

_TOO_MANY_REQUESTS = 429

_GONE = (404, 410)
