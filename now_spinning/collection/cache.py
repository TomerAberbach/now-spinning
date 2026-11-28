from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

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
    age_s: float
    """How long ago ``published`` was fetched."""


class JsonReleaseCache:
    """``save`` blocks on an fsync, so it is called on a thread."""

    def __init__(self, path: Path, usernames: Sequence[str]):
        self._file = CacheFile(path)
        self._usernames = list(usernames)

    def load(self, ttl_hours: float) -> Fetched | None:
        """None where nothing was kept within ``ttl_hours``."""
        payload = as_object(self._file.read())
        if not payload:
            return None
        try:
            age_s = max(0.0, utc_now().timestamp() - payload.get("fetched_at", 0))
            if age_s > ttl_hours * 3600.0:
                return None
            if payload.get("usernames", []) != self._usernames:
                return None
            if payload.get("version") != _CACHE_VERSION:
                return None
            return Fetched(
                AsPublished(
                    from_cached(cached_release)
                    for cached_release in payload.get("releases", [])
                ),
                age_s,
            )
        except (KeyError, TypeError):
            return None

    def save(self, published: AsPublished) -> None:
        payload = {
            "version": _CACHE_VERSION,
            "fetched_at": utc_now().timestamp(),
            "usernames": self._usernames,
            "releases": [as_cached(release) for release in published],
        }
        self._file.write(payload)


_CACHE_VERSION = 4
"""Moved when a field is added that a process must have now rather than once the TTL
expires. A missing field otherwise loads as its default."""


def read_cache(path: Path) -> list[Release]:
    return read_fetch(path)[0]


def read_fetch(path: Path) -> tuple[list[Release], datetime | None]:
    """The releases and when they were fetched, where that was kept."""
    payload = as_object(read_json(path))
    cached_releases = payload.get("releases")
    if cached_releases is None:
        raise ValueError(f"{path}: not a collection cache")
    fetched_at = number(payload.get("fetched_at"))
    return (
        [
            from_cached(as_object(cached_release))
            for cached_release in as_array(cached_releases)
        ],
        None if fetched_at is None else datetime.fromtimestamp(fetched_at, UTC),
    )


async def load_or_fetch_collection(
    source: ReleaseSource, release_cache: JsonReleaseCache, *, ttl_hours: float
) -> Fetched:
    fetched = release_cache.load(ttl_hours)
    if fetched is None:
        try:
            fetched = Fetched(await source.fetch_all(), age_s=0.0)
        except Exception as error:
            fetched = release_cache.load(float("inf"))
            if fetched is None:
                raise
            journal.write(
                entries.CollectionCacheStale.of(error, releases=len(fetched.published))
            )
        else:
            await to_thread(release_cache.save, fetched.published)
    journal.write(entries.CollectionLoaded(releases=len(fetched.published)))
    return fetched
