from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

import httpx2

from ... import journal
from ...config import DiscogsConfig
from ...files import as_object
from ...journal import entries
from ..pacing import Pacer
from ..release import Release
from ..source import AsPublished, ContactSource, ReleaseSource
from .api import RATE_LIMIT, DiscogsApi, Gone
from .documents import (
    UnexpectedPayload,
    formats_are_vinyl,
    label_contact,
    master_id,
    normalize_release,
    required_listing,
)

__all__ = ["DiscogsSource", "UnexpectedPayload"]


class DiscogsSource(ReleaseSource, ContactSource):
    """Every request a source makes, a fetch or a company page, goes through
    one pacer, so the token is paced as one."""

    def __init__(
        self,
        config: DiscogsConfig,
        token: str,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        pacer: Pacer | None = None,
    ):
        self._config = config
        self._token = token
        self._transport = transport
        self._pacer = pacer or Pacer(RATE_LIMIT)
        # Kept for the process, so a listing that still names a gone release
        # costs one request per full fetch rather than one per additions fetch.
        self._unavailable_ids: set[int] = set()

    async def fetch_all(
        self, fetched: Callable[[int], None] = lambda _: None
    ) -> AsPublished:
        return await self._fetch(_every_page, set(), fetched)

    async def fetch_added(self, known_ids: set[int]) -> AsPublished:
        return await self._fetch(_newest_page, known_ids | self._unavailable_ids)

    async def _fetch(
        self,
        page_through: Callable[[DiscogsApi, str], AsyncIterator[dict[str, Any]]],
        seen_ids: set[int],
        fetched: Callable[[int], None] = lambda _: None,
    ) -> AsPublished:
        async with aclosing(self._api()) as api:
            releases: list[Release] = []
            for username in await self._usernames(api):
                async for listing_document in page_through(api, username):
                    release = await self._release_if_new(
                        api, listing_document, seen_ids
                    )
                    if release is not None:
                        releases.append(release)
                        fetched(len(releases))
            return AsPublished(releases)

    async def _usernames(self, api: DiscogsApi) -> list[str]:
        return self._config.usernames or [await api.identity()]

    async def contact(self, company_id: int) -> str | None:
        async with aclosing(self._api()) as api:
            try:
                label_document = await api.label(company_id)
            except Gone:
                return None
        return label_contact(label_document)

    async def _release_if_new(
        self, api: DiscogsApi, listing_document: dict[str, Any], seen_ids: set[int]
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
        except Gone as gone:
            # The listing still names it, so the fetch goes on without it rather
            # than failing on every fetch until the listing catches up.
            self._unavailable_ids.add(release_id)
            journal.write(
                entries.CollectionReleaseUnavailable(
                    release_id=release_id, status=gone.status
                )
            )
            return None
        return normalize_release(
            release_document, listing_document, await _master(api, release_document)
        )

    def _api(self) -> DiscogsApi:
        return DiscogsApi(
            self._config, self._token, transport=self._transport, pacer=self._pacer
        )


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


async def _master(
    api: DiscogsApi, release_document: dict[str, Any]
) -> dict[str, Any] | None:
    """A second request per release, for the only date that is about the
    music rather than the pressing. None where Discogs no longer serves
    the master, since the release stands without the date."""
    master = master_id(release_document)
    if master is None:
        return None
    try:
        return await api.master(master)
    except Gone:
        return None
