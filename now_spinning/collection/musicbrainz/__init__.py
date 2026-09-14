"""The MusicBrainz API alone: what it serves about works and the artists they
are credited to, under one pacer. Knows nothing about matching."""

from __future__ import annotations

import httpx2

from ...config import MusicBrainzConfig
from ..pacing import Pacer, RateLimit
from ..source import WorkSearch, WorkSource
from ..work import FiledTrack, ReleaseListing
from .api import PAGE_SIZE, RATE_LIMIT, MusicBrainzApi
from .documents import (
    artists_query,
    parse_artist_search,
    parse_release_search,
    parse_release_tracks,
    parse_work_search,
    releases_query,
    works_query,
)

__all__ = ["MusicBrainzSource", "Pacer", "RateLimit"]


class MusicBrainzSource(WorkSource):
    """Every request goes through one pacer, so the address is paced as one.
    The connection is held open for the source's lifetime, and ``aclose``
    releases it."""

    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        rate_limit: RateLimit | None = None,
    ):
        self._api = MusicBrainzApi(
            config, transport=transport, pacer=Pacer(rate_limit or RATE_LIMIT)
        )

    async def works_named(self, title: str) -> WorkSearch:
        count, works = parse_work_search(
            await self._api.search_works(works_query(title))
        )
        return WorkSearch(works=works, complete=count <= PAGE_SIZE)

    async def artists_named(self, name: str) -> tuple[tuple[str, ...], ...]:
        return parse_artist_search(await self._api.search_artists(artists_query(name)))

    async def releases_titled(
        self, title: str, artist: str
    ) -> tuple[ReleaseListing, ...]:
        return parse_release_search(
            await self._api.search_releases(releases_query(title, artist))
        )

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        return parse_release_tracks(await self._api.release(release_id))

    async def aclose(self) -> None:
        await self._api.aclose()
