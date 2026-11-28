from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .cache import read_fetched, release_cache_path
from .durations import DurationCache, duration_cache_path
from .live import overlaid
from .release import Release
from .works import WorkCache, work_cache_path


@dataclass(frozen=True)
class CollectionRead:
    releases: Sequence[Release] = ()
    fetched_at: datetime | None = None
    """None where no collection was read."""


class CollectionReader:
    """Reads the collection another process keeps, with what its caches hold
    now laid over it. That process's finds can be behind, because it lays them
    over again only when its collection generation moves. Reads the caches
    again only where one changed. Blocks."""

    def __init__(
        self, cache_dir: Path, *, works: bool, releases_path: Path | None = None
    ):
        """``works`` is whether what is filed on MusicBrainz is laid over the
        tracklists. ``releases_path`` is the collection cache, where it is not
        the one in ``cache_dir``."""
        self._releases_path = releases_path or release_cache_path(cache_dir)
        self._cache_dir = cache_dir
        self._works = works
        self._cache_paths = (
            self._releases_path,
            duration_cache_path(cache_dir),
            work_cache_path(cache_dir) if works else None,
        )
        self._last: tuple[_Versions, CollectionRead] | None = None

    def read(self) -> CollectionRead:
        # Before the files, so one replaced while they are read is read again.
        versions = tuple(_version(path) for path in self._cache_paths)
        last = self._last
        if last is not None and last[0] == versions:
            return last[1]
        collection = self._read()
        self._last = (versions, collection)
        return collection

    def _read(self) -> CollectionRead:
        try:
            fetched = read_fetched(self._releases_path)
        except (KeyError, TypeError, ValueError):
            return CollectionRead()
        return CollectionRead(
            overlaid_from(self._cache_dir, fetched.published, works=self._works),
            fetched.fetched_at,
        )


def overlaid_from(
    cache_dir: Path, published: Sequence[Release], *, works: bool
) -> tuple[Release, ...]:
    """``published`` with what the caches in ``cache_dir`` hold now laid over,
    what is filed on MusicBrainz only where ``works``."""
    return overlaid(
        published,
        DurationCache(duration_cache_path(cache_dir)),
        WorkCache(work_cache_path(cache_dir)) if works else None,
    )


_Versions = tuple[tuple[int, int, int] | None, ...]


def _version(path: Path | None) -> tuple[int, int, int] | None:
    if path is None:
        return None
    try:
        status = path.stat()
    except OSError:
        return None
    return (status.st_ino, status.st_size, status.st_mtime_ns)
