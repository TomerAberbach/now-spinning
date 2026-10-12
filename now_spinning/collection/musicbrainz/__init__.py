"""The MusicBrainz API alone: what it serves about works and the artists they
are credited to, and the front covers in its archive, under one pacer. Knows
nothing about matching."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx2

from ...config import MusicBrainzConfig
from ..pacing import Pacer
from ..release import Release
from ..source import (
    CoverSource,
    FoundCover,
    WorkSearch,
    WorkSource,
    WorkSourceUnavailable,
)
from ..work import FiledTrack, ReleaseListing
from .api import PAGE_SIZE, RATE_LIMIT, MusicBrainzApi
from .archive import CoverArtArchive, Entity
from .documents import (
    artists_query,
    barcodes_query,
    discogs_url,
    parse_artist_search,
    parse_exact_ids,
    parse_linked,
    parse_release_search,
    parse_release_tracks,
    parse_work_search,
    release_groups_query,
    releases_query,
    works_query,
)

__all__ = ["MusicBrainzCovers", "MusicBrainzSource", "new_pacer"]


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
        self, title: str, artist: str
    ) -> tuple[ReleaseListing, ...]:
        return parse_release_search(
            await self._api.search_releases(releases_query(title, artist))
        )

    async def release_tracks(self, release_id: str) -> tuple[FiledTrack, ...]:
        return parse_release_tracks(await self._api.release(release_id))

    async def aclose(self) -> None:
        await self._api.aclose()


class MusicBrainzCovers(CoverSource):
    """Finds a release's front cover on the Cover Art Archive: the pressing's
    own first, filed under the release MusicBrainz links to its Discogs page
    or under its barcode, then its album's, which may be another edition's."""

    def __init__(
        self,
        config: MusicBrainzConfig,
        *,
        pacer: Pacer,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self._api = MusicBrainzApi(config, transport=transport, pacer=pacer)
        self._archive = CoverArtArchive(config, transport=transport)

    async def front_cover(self, release: Release) -> FoundCover | None:
        """A candidate the archive cannot serve right now is passed over for
        the next. Where none had a cover and one could not be served, raises
        rather than answer that there is none."""
        unavailable: WorkSourceUnavailable | None = None
        async for entity, mbid, via in self._candidates(release):
            try:
                image = await self._archive.front(entity, mbid)
            except WorkSourceUnavailable as error:
                unavailable = error
                continue
            if image is not None:
                return FoundCover(image, via=via)
        if unavailable is not None:
            raise unavailable
        return None

    async def _candidates(
        self, release: Release
    ) -> AsyncIterator[tuple[Entity, str, str]]:
        """Likeliest first, each lookup made only once everything before it
        had no cover."""
        async for candidate in self._pressings(release):
            yield candidate
        async for candidate in self._albums(release):
            yield candidate

    async def _pressings(
        self, release: Release
    ) -> AsyncIterator[tuple[Entity, str, str]]:
        for mbid in await self._linked("release", release.discogs_id, "release"):
            yield "release", mbid, "release"
        if release.barcodes:
            payload = await self._api.search_releases(barcodes_query(release.barcodes))
            for mbid in parse_exact_ids(payload, "releases"):
                yield "release", mbid, "barcode"

    async def _albums(self, release: Release) -> AsyncIterator[tuple[Entity, str, str]]:
        if release.master_id is not None:
            for mbid in await self._linked(
                "master", release.master_id, "release_group"
            ):
                yield "release-group", mbid, "master"
        query = release_groups_query(release.title, release.artist)
        payload = await self._api.search_release_groups(query)
        for mbid in parse_exact_ids(payload, "release-groups"):
            yield "release-group", mbid, "search"

    async def _linked(
        self, entity: str, discogs_id: int, target: str
    ) -> tuple[str, ...]:
        payload = await self._api.url(
            discogs_url(entity, discogs_id), inc=f"{target.replace('_', '-')}-rels"
        )
        return () if payload is None else parse_linked(payload, target)

    async def aclose(self) -> None:
        await self._api.aclose()
        await self._archive.aclose()
