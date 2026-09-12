from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path

from .. import journal
from ..files import as_array, as_object, read_json, write_json
from ..journal import entries
from ..thread import to_thread
from .release import Release, as_cached, from_cached
from .source import AsPublished, ReleaseSource

# Moved when a field is added that a session must have now rather than once the
# TTL expires. A missing field otherwise loads as its default.
_CACHE_VERSION = 2


class ReleaseCache(ABC):
    """``save`` blocks on an fsync, so it is called on a thread."""

    @abstractmethod
    def load(self, ttl_hours: float) -> AsPublished | None:
        """None where nothing was kept within ``ttl_hours``."""
        ...

    @abstractmethod
    def save(self, published: AsPublished) -> None: ...


class JsonReleaseCache(ReleaseCache):
    def __init__(self, path: Path, usernames: Sequence[str]):
        self._path = path
        self._usernames = list(usernames)

    def load(self, ttl_hours: float) -> AsPublished | None:
        payload = as_object(read_json(self._path))
        if not payload:
            return None
        try:
            age_hours = (time.time() - payload.get("fetched_at", 0)) / 3600.0
            if age_hours > ttl_hours:
                return None
            if payload.get("usernames", []) != self._usernames:
                return None
            if payload.get("version") != _CACHE_VERSION:
                return None
            return AsPublished(
                from_cached(cached_release)
                for cached_release in payload.get("releases", [])
            )
        except (KeyError, TypeError):
            return None

    def age_s(self) -> float:
        """How long ago the kept releases were fetched, or zero where nothing
        is kept."""
        payload = as_object(read_json(self._path))
        fetched_at = payload.get("fetched_at")
        if not isinstance(fetched_at, (int, float)):
            return 0.0
        return max(0.0, time.time() - fetched_at)

    def save(self, published: AsPublished) -> None:
        payload = {
            "version": _CACHE_VERSION,
            "fetched_at": time.time(),
            "usernames": self._usernames,
            "releases": [as_cached(release) for release in published],
        }
        try:
            write_json(self._path, payload)
        except OSError as error:
            journal.write(
                entries.CollectionCacheUnwritable.of(error, path=str(self._path))
            )


def read_cache(path: Path) -> list[Release]:
    cached_releases = as_object(read_json(path)).get("releases")
    if cached_releases is None:
        raise ValueError(f"{path}: not a collection cache")
    return [
        from_cached(as_object(cached_release))
        for cached_release in as_array(cached_releases)
    ]


async def load_or_fetch_collection(
    source: ReleaseSource, release_cache: ReleaseCache, *, ttl_hours: float
) -> AsPublished:
    published = release_cache.load(ttl_hours)
    if published is None:
        try:
            published = await source.fetch_all()
        except Exception as error:
            published = release_cache.load(float("inf"))
            if published is None:
                raise
            journal.write(
                entries.CollectionCacheStale.of(error, releases=len(published))
            )
        else:
            await to_thread(release_cache.save, published)
    journal.write(entries.CollectionLoaded(releases=len(published)))
    return published
