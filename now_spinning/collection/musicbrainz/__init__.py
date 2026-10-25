"""The MusicBrainz API alone: what it serves about works and the artists they
are credited to, under one pacer. Knows
nothing about matching."""

from __future__ import annotations

import httpx2

from ...config import MusicBrainzConfig
from ..pacing import Pacer
from ..source import (
    WorkSearch,
    WorkSource,
)
from ..work import FiledRelease, FiledTrack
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

__all__ = ["MusicBrainzSource", "new_pacer"]


def new_pacer() -> Pacer:
    """MusicBrainz paces the address as one, so every source of one process is
    handed the same pacer."""
    return Pacer(RATE_LIMIT)


class MusicBrainzSource(WorkSource):
    """The connection is held open for the source's lifetime, and ``aclose``
    releases it."""

    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        pacer: Pacer,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self._api = MusicBrainzApi(config, transport=transport, pacer=pacer)

    async def works_named(self, title: str) -> WorkSearch:
        count, works = parse_work_search(
            await self._api.search_works(works_query(title))
        )
        return WorkSearch(works=works, complete=count <= PAGE_SIZE)

    async def artists_named(self, name: str) -> tuple[tuple[str, ...], ...]:
        return parse_artist_search(await self._api.search_artists(artists_query(name)))

    async def releases_titled(
        self, title: str, artist: str | None
    ) -> tuple[FiledRelease, ...]:
        return parse_release_search(
            await self._api.search_releases(releases_query(title, artist))
        )

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        return parse_release_tracks(await self._api.release(release_id))

    async def aclose(self) -> None:
        await self._api.aclose()
