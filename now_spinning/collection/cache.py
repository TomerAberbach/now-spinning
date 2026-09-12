from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path

from .. import journal
from ..files import as_array, as_object, read_json, write_json
from ..journal import entries
from .release import Release, as_cached, from_cached
from .source import AsPublished, ReleaseSource

# Moved when a field is added that a session must have now rather than once the
# TTL expires. A missing field otherwise loads as its default.
_CACHE_VERSION = 2


class ReleaseStore(ABC):
    """``save`` blocks on an fsync, so it is called on a thread."""

    @abstractmethod
    def load(self, ttl_hours: float) -> AsPublished | None:
        """None where nothing was kept within ``ttl_hours``."""
        ...

    @abstractmethod
    def save(self, releases: AsPublished) -> None: ...


class JsonReleaseStore(ReleaseStore):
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
            return AsPublished(from_cached(r) for r in payload.get("releases", []))
        except (KeyError, TypeError):
            return None

    def save(self, releases: AsPublished) -> None:
        payload = {
            "version": _CACHE_VERSION,
            "fetched_at": time.time(),
            "usernames": self._usernames,
            "releases": [as_cached(r) for r in releases],
        }
        try:
            write_json(self._path, payload)
        except OSError as error:
            journal.write(
                entries.CollectionCacheUnwritable.of(error, path=str(self._path))
            )


def read_cache(path: Path) -> list[Release]:
    releases = as_object(read_json(path)).get("releases")
    if releases is None:
        raise ValueError(f"{path}: not a collection cache")
    return [from_cached(as_object(r)) for r in as_array(releases)]


async def load_or_fetch_collection(
    source: ReleaseSource, store: ReleaseStore, *, ttl_hours: float
) -> AsPublished:
    releases = store.load(ttl_hours)
    if releases is None:
        try:
            releases = await source.fetch_all()
        except Exception as error:
            releases = store.load(float("inf"))
            if releases is None:
                raise
            journal.write(
                entries.CollectionCacheStale.of(error, releases=len(releases))
            )
        else:
            store.save(releases)
    journal.write(entries.CollectionLoaded(releases=len(releases)))
    return releases
