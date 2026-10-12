"""The front covers kept between processes: one image a release, beside the
releases looked up and found to have none."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from .. import journal, thread
from ..clock import utc_now
from ..files import CacheFile, as_object, moment, replace_durably, stamp
from ..journal import entries
from .collection import Collection
from .release import by_id
from .source import CoverSource


def cover_dir(cache_dir: Path) -> Path:
    return cache_dir / "covers"


class Covers(ABC):
    @abstractmethod
    async def fetch(self, release_id: int) -> bool:
        """Keep the release's front cover where one can be found, unless one is
        kept already or was looked for lately. True where this call kept a
        cover. Raises where the source could not answer."""
        ...

    @abstractmethod
    def kept(self, release_id: int) -> Path | None:
        """The image kept for the release. Reads the disk."""
        ...

    async def aclose(self) -> None:  # noqa: B027
        """Release whatever the covers hold open. Holds nothing by default."""


class CoverCache(Covers):
    """A release found to have no cover is looked up again after ``ttl``,
    since an editor may file one meanwhile. One fetch runs at a time, so a
    second fetch of a release finds what the first kept, and the record of
    releases with none is rewritten by one fetch at a time."""

    def __init__(
        self,
        directory: Path,
        collection: Collection,
        source: CoverSource,
        *,
        ttl: timedelta,
        wall_clock: Callable[[], datetime] = utc_now,
    ):
        self._directory = directory
        self._collection = collection
        self._source = source
        self._ttl = ttl
        self._wall_clock = wall_clock
        self._missing = CacheFile(directory / "missing.json")
        self._one_at_a_time = asyncio.Lock()

    async def fetch(self, release_id: int) -> bool:
        async with self._one_at_a_time:
            return await self._fetch(release_id)

    async def _fetch(self, release_id: int) -> bool:
        if await thread.to_thread(self._known, release_id):
            return False
        release = by_id(self._collection.releases, release_id)
        if release is None:
            return False
        found = await self._source.front_cover(release)
        if found is None:
            await thread.to_thread(self._mark_missing, release_id)
            journal.write(entries.CoverMissing(release_id=release_id))
            return False
        await thread.to_thread(replace_durably, self._path(release_id), found.image)
        journal.write(entries.CoverFound(release_id=release_id, via=found.via))
        return True

    def kept(self, release_id: int) -> Path | None:
        path = self._path(release_id)
        return path if path.exists() else None

    async def aclose(self) -> None:
        await self._source.aclose()

    def _known(self, release_id: int) -> bool:
        if self.kept(release_id) is not None:
            return True
        looked_at = moment(self._missing_at().get(str(release_id)))
        return looked_at is not None and self._wall_clock() - looked_at < self._ttl

    def _mark_missing(self, release_id: int) -> None:
        self._missing.write(
            {**self._missing_at(), str(release_id): stamp(self._wall_clock())}
        )

    def _missing_at(self) -> dict[str, object]:
        return as_object(self._missing.read())

    def _path(self, release_id: int) -> Path:
        # The archive serves its thumbnails as JPEG.
        return self._directory / f"{release_id}.jpg"
