from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx2

from ...config import DiscogsConfig
from ...files import as_object
from ..release import Release
from ..source import AsPublished, ContactSource, ReleaseSource
from .api import DiscogsApi, RateLimit, opened
from .documents import (
    UnexpectedPayload,
    formats_are_vinyl,
    normalize_release,
    required_listing,
)

__all__ = ["DiscogsSource", "RateLimit", "UnexpectedPayload"]


class DiscogsSource(ReleaseSource, ContactSource):
    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._config = config
        self._token = token
        self._client = client
        self._rate_limit = rate_limit

    async def fetch_all(self) -> AsPublished:
        return await self._fetch(_every_page, set())

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        return await self._fetch(_newest_page, set(known_ids))

    async def contact(self, company_id: int) -> str | None:
        async with opened(
            self._config, self._token, self._client, self._rate_limit
        ) as api:
            try:
                contact = (await api.label(company_id)).get("contact_info")
            except httpx2.HTTPError:
                return None
        return contact if isinstance(contact, str) else None

    async def _fetch(
        self,
        listing: Callable[[DiscogsApi, str], AsyncIterator[dict[str, Any]]],
        seen: set[int],
    ) -> AsPublished:
        async with opened(
            self._config, self._token, self._client, self._rate_limit
        ) as api:
            releases: list[Release] = []
            for username in await self._usernames(api):
                async for item in listing(api, username):
                    release = await _release_if_new(api, item, seen)
                    if release is not None:
                        releases.append(release)
            return AsPublished(releases)

    async def _usernames(self, api: DiscogsApi) -> list[str]:
        return self._config.usernames or [await api.identity()]


async def _release_if_new(
    api: DiscogsApi, item: dict[str, Any], seen: set[int]
) -> Release | None:
    info = as_object(item.get("basic_information"))
    release_id = info.get("id")
    if not isinstance(release_id, int):
        raise UnexpectedPayload("a listed release has no ID")
    if release_id in seen:
        return None
    if not formats_are_vinyl(info.get("formats")):
        return None
    seen.add(release_id)
    release = await api.release(release_id)
    return normalize_release(release, item, await _master(api, release))


async def _master(api: DiscogsApi, release: dict[str, Any]) -> dict[str, Any] | None:
    """A second request per release, for the only date that is about the
    recording rather than the pressing."""
    master_id = release.get("master_id")
    if not isinstance(master_id, int) or master_id <= 0:
        return None
    return await api.master(master_id)


async def _every_page(api: DiscogsApi, username: str) -> AsyncIterator[dict[str, Any]]:
    page = 1
    while True:
        payload = await api.collection_page(username, page=page, newest_first=False)
        for item in required_listing(payload.get("releases"), "the collection page"):
            yield as_object(item)
        pages = as_object(payload.get("pagination")).get("pages") or 1
        if page >= int(pages):
            return
        page += 1


async def _newest_page(api: DiscogsApi, username: str) -> AsyncIterator[dict[str, Any]]:
    payload = await api.collection_page(username, page=1, newest_first=True)
    for item in required_listing(payload.get("releases"), "the collection page"):
        yield as_object(item)
