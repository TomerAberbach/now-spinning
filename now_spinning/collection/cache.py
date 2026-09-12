"""The copy of the collection kept between processes.

A fetch costs a request per release, so what the last one found is written
to a JSON file and read back at the next startup while it is within its TTL.
:class:`ReleaseStore` is that capability behind an interface, so whatever
keeps a collection current saves through it without knowing about files,
and :class:`JsonReleaseStore` is the file. :func:`load_or_fetch_collection`
is the startup policy over a source and a store: the store first, the source
when the store has nothing fresh, and the stale store when the source cannot
be reached.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from .. import journal
from ..files import as_array, as_object, read_json, write_json
from ..journal import entries
from .release import Release, as_cached, from_cached
from .source import AsPublished, ReleaseSource

# What the cache holds. Moved when a field is added that a session would
# otherwise go without until the TTL expired, which for the metadata behind a
# fact is a day of saying nothing it could have said.
_CACHE_VERSION = 2


class ReleaseStore(ABC):
    """Where a fetched collection is kept for the next process to start.

    What is stored is the fetched view, as the source published it, so what
    comes back is an :class:`AsPublished` like a fetch's own. Saving is an
    fsync, which is blocking however it is written, so a caller hands it to
    a thread.
    """

    @abstractmethod
    def load(self, ttl_hours: float) -> AsPublished | None:
        """The releases kept, where they were kept within ``ttl_hours``."""
        ...

    @abstractmethod
    def save(self, releases: Sequence[Release]) -> None:
        """Keep these releases for the next process to start."""
        ...


class JsonReleaseStore(ReleaseStore):
    """The collection cache as one JSON file.

    ``usernames`` are the collections the releases were fetched for, and a
    file fetched for a different set is ignored whatever its age, so an edit
    to the configured collections takes effect at the next startup rather
    than once the TTL runs out.
    """

    def __init__(self, path: Path, usernames: Sequence[str]):
        self._path = path
        self._usernames = list(usernames)

    def load(self, ttl_hours: float) -> AsPublished | None:
        return load_cache(self._path, ttl_hours, self._usernames)

    def save(self, releases: Sequence[Release]) -> None:
        save_cache(self._path, releases, self._usernames)


def save_cache(path: Path, releases: Sequence[Release], usernames: list[str]) -> None:
    """Persist the fetched collection, best effort.

    The cache only saves the next startup a fetch, so a filesystem that won't
    take it (a read-only SD card, a full one) costs nothing this session and
    must not cost the session itself.
    """
    payload = {
        "version": _CACHE_VERSION,
        "fetched_at": time.time(),
        "usernames": usernames,
        "releases": [as_cached(r) for r in releases],
    }
    try:
        write_json(path, payload)
    except OSError as error:
        journal.write(entries.CollectionCacheUnwritable.of(error, path=str(path)))


def read_cache(path: Path) -> list[Release]:
    """Every release a cache file holds, whatever its age.

    For the offline scripts, which want the shelf a session would have and
    have no session to ask. A journal's ``from_entry`` will not do: it reads
    the shape a journal records a release in, which is a subset, and the
    fields it leaves out are silently absent rather than an error.
    """
    payload = read_json(path)
    if payload is None:
        raise ValueError(f"{path}: not a collection cache")
    listed: Any = (
        cast("dict[str, Any]", payload).get("releases", payload)
        if isinstance(payload, dict)
        else payload
    )
    return [from_cached(as_object(r)) for r in as_array(listed)]


def load_cache(
    path: Path, ttl_hours: float, usernames: list[str]
) -> AsPublished | None:
    """The cached releases, where the file is within its TTL, was fetched for
    the same set of collections, and holds the fields this version reads.

    A file that cannot be read or does not parse is no cache, and the caller
    fetches instead.
    """
    payload = as_object(read_json(path))
    if not payload:
        return None
    try:
        age_hours = (time.time() - payload.get("fetched_at", 0)) / 3600.0
        if age_hours > ttl_hours:
            return None
        if payload.get("usernames", []) != usernames:
            return None
        if payload.get("version") != _CACHE_VERSION:
            return None
        return AsPublished(from_cached(r) for r in payload.get("releases", []))
    except (KeyError, TypeError):
        # A cache whose schema this version cannot read: fetch instead.
        return None


async def load_or_fetch_collection(
    source: ReleaseSource, store: ReleaseStore, *, ttl_hours: float
) -> AsPublished:
    """The collection's releases, preferring a fresh store over a fetch.

    A fetch that fails falls back to the expired store. The alternative is an
    appliance that a Discogs outage, an expired token, or a boot that beat the
    network stops entirely, while a perfectly serviceable day-old collection
    sits on disk.
    """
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
