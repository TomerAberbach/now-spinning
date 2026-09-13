from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx2

from ... import journal
from ...config import DiscogsConfig
from ...files import as_object
from ...journal import entries
from ..release import Release
from ..source import AsPublished, ContactSource, ReleaseSource
from .api import RATE_LIMIT, DiscogsApi, Pacer, RateLimit, opened
from .documents import (
    UnexpectedPayload,
    formats_are_vinyl,
    normalize_release,
    required_listing,
)

__all__ = ["DiscogsSource", "Pacer", "RateLimit", "UnexpectedPayload"]

# What Discogs answers for a release merged into another or deleted.
_GONE = (404, 410)


class DiscogsSource(ReleaseSource, ContactSource):
    """Every request a source makes, a pass or a company page, goes through
    one pacer. A second source on the same token is handed the first's
    ``pacer``, so the token is paced as one."""

    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
        pacer: Pacer | None = None,
    ):
        self._config = config
        self._token = token
        self._client = client
        self._pacer = pacer or Pacer(rate_limit or RATE_LIMIT)

    @property
    def pacer(self) -> Pacer:
        return self._pacer

    async def fetch_all(self) -> AsPublished:
        return await self._fetch(_every_page, set())

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        return await self._fetch(_newest_page, set(known_ids))

    async def contact(self, company_id: int) -> str | None:
        async with opened(self._config, self._token, self._client, self._pacer) as api:
            try:
                contact = (await api.label(company_id)).get("contact_info")
            except httpx2.HTTPError:
                return None
        return contact if isinstance(contact, str) else None

    async def _fetch(
        self,
        page_through: Callable[[DiscogsApi, str], AsyncIterator[dict[str, Any]]],
        seen_ids: set[int],
    ) -> AsPublished:
        async with opened(self._config, self._token, self._client, self._pacer) as api:
            releases: list[Release] = []
            for username in await self._usernames(api):
                async for listing_document in page_through(api, username):
                    release = await _release_if_new(api, listing_document, seen_ids)
                    if release is not None:
                        releases.append(release)
            return AsPublished(releases)

    async def _usernames(self, api: DiscogsApi) -> list[str]:
        return self._config.usernames or [await api.identity()]


async def _release_if_new(
    api: DiscogsApi, listing_document: dict[str, Any], seen_ids: set[int]
) -> Release | None:
    basic_information = as_object(listing_document.get("basic_information"))
    release_id = basic_information.get("id")
    if not isinstance(release_id, int):
        raise UnexpectedPayload("a listed release has no ID")
    if release_id in seen_ids:
        return None
    if not formats_are_vinyl(basic_information.get("formats")):
        return None
    seen_ids.add(release_id)
    try:
        release_document = await api.release(release_id)
    except httpx2.HTTPStatusError as error:
        status = error.response.status_code
        if status not in _GONE:
            raise
        # The listing still names it, so the pass goes on without it rather
        # than failing on every run until the listing catches up.
        journal.write(
            entries.CollectionReleaseUnavailable(release_id=release_id, status=status)
        )
        return None
    return normalize_release(
        release_document, listing_document, await _master(api, release_document)
    )


async def _master(
    api: DiscogsApi, release_document: dict[str, Any]
) -> dict[str, Any] | None:
    """A second request per release, for the only date that is about the
    recording rather than the pressing. None where Discogs no longer serves
    the master, since the release stands without the date."""
    master_id = release_document.get("master_id")
    if not isinstance(master_id, int) or master_id <= 0:
        return None
    try:
        return await api.master(master_id)
    except httpx2.HTTPStatusError as error:
        if error.response.status_code in _GONE:
            return None
        raise


async def _every_page(api: DiscogsApi, username: str) -> AsyncIterator[dict[str, Any]]:
    page = 1
    while True:
        page_document = await api.collection_page(
            username, page=page, newest_first=False
        )
        for listing_document in required_listing(
            page_document.get("releases"), "the collection page"
        ):
            yield as_object(listing_document)
        pages = as_object(page_document.get("pagination")).get("pages") or 1
        if page >= int(pages):
            return
        page += 1


async def _newest_page(api: DiscogsApi, username: str) -> AsyncIterator[dict[str, Any]]:
    page_document = await api.collection_page(username, page=1, newest_first=True)
    for listing_document in required_listing(
        page_document.get("releases"), "the collection page"
    ):
        yield as_object(listing_document)
