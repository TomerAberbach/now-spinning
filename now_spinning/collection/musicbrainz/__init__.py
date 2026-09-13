"""The MusicBrainz API alone: what it serves about works and the artists they
are credited to, under one pacer. Knows nothing about matching."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx2

from ...config import MusicBrainzConfig
from ..pacing import Pacer, RateLimit
from ..source import WorkLookup, WorkSearch, WorkSource
from ..work import FiledTrack, ReleaseListing
from .api import PAGE_SIZE, RATE_LIMIT, MusicBrainzApi, opened
from .documents import (
    parse_artist_names,
    parse_release_search,
    parse_release_tracks,
    parse_work_search,
    releases_query,
    works_query,
)

__all__ = ["MusicBrainzLookup", "MusicBrainzSource", "Pacer", "RateLimit"]


class MusicBrainzLookup(WorkLookup):
    """An artist is looked up once per pass, because the works of a
    collection share their composers."""

    def __init__(self, api: MusicBrainzApi):
        self._api = api
        self._artist_names: dict[str, tuple[str, ...]] = {}
        self._searches: dict[str, WorkSearch] = {}

    async def works_named(self, title: str) -> WorkSearch:
        """A name searched for again in the pass, an other name two works
        share, is answered from the pass's own memory."""
        search = self._searches.get(title)
        if search is None:
            count, works = parse_work_search(
                await self._api.search_works(works_query(title))
            )
            search = WorkSearch(works=works, complete=count <= PAGE_SIZE)
            self._searches[title] = search
        return search

    async def artist_names(self, artist_id: str) -> tuple[str, ...]:
        names = self._artist_names.get(artist_id)
        if names is None:
            names = parse_artist_names(await self._api.artist(artist_id))
            self._artist_names[artist_id] = names
        return names

    async def releases_titled(
        self, title: str, artist: str
    ) -> tuple[ReleaseListing, ...]:
        return parse_release_search(
            await self._api.search_releases(releases_query(title, artist))
        )

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        return parse_release_tracks(await self._api.release(release_id))


class MusicBrainzSource(WorkSource):
    """Every pass goes through one pacer, so the address is paced as one."""

    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        client: httpx2.AsyncClient | None = None,
        rate_limit: RateLimit | None = None,
        pacer: Pacer | None = None,
    ):
        self._config = config
        self._client = client
        self._pacer = pacer or Pacer(rate_limit or RATE_LIMIT)

    @asynccontextmanager
    async def opened(self) -> AsyncGenerator[WorkLookup]:
        async with opened(self._config, self._client, self._pacer) as api:
            yield MusicBrainzLookup(api)
