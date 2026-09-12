"""The Discogs HTTP API: transport and pacing, and nothing about documents.

The API is called directly over ``httpx2`` rather than through
``python3-discogs-client``, because that client is synchronous: a pass over
the collection is a request per release, and every one of them stopped the
analysis loop or occupied a thread for as long as Discogs took to answer.
The contract used here is five GETs and a page cursor.
"""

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

# The status Discogs turns a request away with once the window is full.
_TOO_MANY_REQUESTS = 429


@dataclass(frozen=True)
class RateLimit:
    """How a pass paces itself against Discogs's cap, and what it does when it
    is turned away anyway.

    Every one of these is a wait a pass sits out or a count it works against,
    so a caller driving one has to be able to say something shorter: settings
    read off an object the pass was handed, rather than module constants
    resolved wherever they happen to be read.
    """

    # Discogs allows 60 requests a minute against a token, measured over a
    # sliding window, and answers 429 past it. Spacing requests evenly holds a
    # pass under the cap without ever having to be turned away and wait a
    # minute for the window to clear.
    min_request_interval_s: float = 1.0
    # How many times a refused request waits and asks again before the pass
    # gives up. A rate limit clears in under a minute, so anything still
    # refusing after two waits is not a rate limit, and the pass runs again on
    # the TTL.
    max_waits: int = 2
    # What to wait when a 429 arrives anyway and has no Retry-After.
    default_retry_after_s: float = 60.0


# One listing page is 100 items, the most Discogs serves at once.
_PER_PAGE = 100


class Api:
    """Authenticated GETs against Discogs, evenly spaced.

    One at a time, because the rate limit is per token rather than per
    connection, so requests in flight together only arrive at the cap sooner.
    """

    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._rate_limit = rate_limit or RateLimit()
        # The token goes in a header rather than the query string Discogs also
        # accepts, so nothing logging a URL logs the credential with it. The
        # user agent Discogs also insists on rides on the client, since every
        # service wants one and none of them wants a different one.
        self._headers = {"Authorization": f"Discogs token={token}"}
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)
        self._next_request_at = 0.0

    async def aclose(self) -> None:
        await self._http.aclose()

    async def identity(self) -> str:
        """The username the token belongs to."""
        return cast("str", (await self.get("/oauth/identity"))["username"])

    async def master(self, master_id: int) -> dict[str, Any]:
        return await self.get(f"/masters/{master_id}")

    async def release(self, release_id: int) -> dict[str, Any]:
        """One release, with its tracklist."""
        return await self.get(f"/releases/{release_id}")

    async def label(self, company_id: int) -> dict[str, Any]:
        """One company's page: a label, a plant or a studio, which Discogs
        files alike."""
        return await self.get(f"/labels/{company_id}")

    async def collection_page(
        self, username: str, *, page: int, newest_first: bool
    ) -> dict[str, Any]:
        """One page of a user's collection listing.

        Sorted newest-first for a targeted pass, so every addition since the
        last one is on the first page.
        """
        params: dict[str, str | int] = {"per_page": _PER_PAGE, "page": page}
        if newest_first:
            params |= {"sort": "added", "sort_order": "desc"}
        return await self.get(
            f"/users/{username}/collection/folders/0/releases", params=params
        )

    async def get(
        self, path: str, *, params: dict[str, str | int] | None = None
    ) -> dict[str, Any]:
        """The JSON document at ``path``, waiting out a rate limit if asked to.

        The last refusal is raised rather than waited out, because there is no
        request left for the wait to buy a slot for.
        """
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
) -> AsyncGenerator[Api]:
    """An API open for the length of one pass.

    A pass runs once a day, or once an hour at its most frequent, so a
    connection pool held between them would spend nearly all its life idle.
    Within a pass the connection is reused across every request.
    """
    api = Api(config, token, client=client, rate_limit=rate_limit)
    try:
        yield api
    finally:
        await api.aclose()
