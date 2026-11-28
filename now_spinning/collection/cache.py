from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import journal
from ..clock import utc_now
from ..files import CacheFile, as_array, as_object, number, read_json
from ..journal import entries
from ..thread import to_thread
from .release import Release, as_cached, from_cached
from .source import AsPublished, ReleaseSource


def release_cache_path(cache_dir: Path) -> Path:
    return cache_dir / "discogs.json"


@dataclass(frozen=True)
class Fetched:
    published: AsPublished
    fetched_at: datetime | None
    """When the last full fetch ended, or None where that was not kept."""

    def age_s(self, now: datetime) -> float:
        """Infinite where ``fetched_at`` is None."""
        if self.fetched_at is None:
            return math.inf
        return max(0.0, (now - self.fetched_at).total_seconds())


class JsonReleaseCache:
    """``save`` blocks on an fsync, so it is called on a thread."""

    def __init__(self, path: Path, usernames: Sequence[str]):
        self._file = CacheFile(path)
        self._usernames = list(usernames)

    def load(self, ttl_hours: float) -> Fetched | None:
        """None where nothing was kept within ``ttl_hours``."""
        payload = as_object(self._file.read())
        if payload.get("usernames", []) != self._usernames:
            return None
        if payload.get("version") != _CACHE_VERSION:
            return None
        try:
            fetched = _fetched_in(payload)
        except (KeyError, TypeError, ValueError):
            return None
        return None if fetched.age_s(utc_now()) > ttl_hours * 3600.0 else fetched

    def save(self, fetched: Fetched) -> None:
        fetched_at = fetched.fetched_at
        payload = {
            "version": _CACHE_VERSION,
            "fetched_at": None if fetched_at is None else fetched_at.timestamp(),
            "usernames": self._usernames,
            "releases": [as_cached(release) for release in fetched.published],
        }
        self._file.write(payload)


_CACHE_VERSION = 4
"""Moved when a field is added that a process must have now rather than once the TTL
expires. A missing field otherwise loads as its default."""


def read_cache(path: Path) -> list[Release]:
    return list(read_fetched(path).published)


def read_fetched(path: Path) -> Fetched:
    """What the cache at ``path`` holds, whatever its age and whoever it was
    fetched for."""
    try:
        return _fetched_in(as_object(read_json(path)))
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def _fetched_in(payload: dict[str, Any]) -> Fetched:
    cached_releases = payload.get("releases")
    if cached_releases is None:
        raise ValueError("not a collection cache")
    fetched_at = number(payload.get("fetched_at"))
    return Fetched(
        AsPublished(
            from_cached(as_object(cached_release))
            for cached_release in as_array(cached_releases)
        ),
        None if fetched_at is None else datetime.fromtimestamp(fetched_at, UTC),
    )


async def load_or_fetch_collection(
    source: ReleaseSource, release_cache: JsonReleaseCache, *, ttl_hours: float
) -> Fetched:
    fetched = release_cache.load(ttl_hours)
    if fetched is None:
        try:
            fetched = Fetched(await source.fetch_all(), utc_now())
        except Exception as error:
            fetched = release_cache.load(float("inf"))
            if fetched is None:
                raise
            journal.write(
                entries.CollectionCacheStale.of(error, releases=len(fetched.published))
            )
        else:
            await to_thread(release_cache.save, fetched)
    journal.write(entries.CollectionLoaded(releases=len(fetched.published)))
    return fetched
