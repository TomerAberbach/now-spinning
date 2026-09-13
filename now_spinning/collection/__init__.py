"""The collection a process reads, built from its config, and the fetched view
the offline report reads."""

from __future__ import annotations

from ..clock import utc_now
from ..config import DiscogsConfig, Secrets
from .cache import JsonReleaseCache, load_or_fetch_collection
from .collection import Collection
from .discogs import DiscogsSource
from .durations import DurationCache
from .live import LiveCollection
from .source import AsPublished


async def build_collection(
    config: DiscogsConfig, secrets: Secrets
) -> tuple[Collection, DiscogsSource]:
    """The collection and the source it was fetched from. The source paces
    every request under the one token, so anything else fetched from Discogs
    goes through it."""
    source, release_cache = _discogs(config, secrets)
    releases = await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.cache_ttl_hours
    )
    collection = LiveCollection(
        releases,
        source=source,
        release_cache=release_cache,
        duration_cache=DurationCache(config.durations_cache_path),
        config=config,
        wall_clock=utc_now,
        cache_age_s=release_cache.age_s(),
    )
    return collection, source


async def fetch_published(config: DiscogsConfig, secrets: Secrets) -> AsPublished:
    source, release_cache = _discogs(config, secrets)
    return await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.cache_ttl_hours
    )


def _discogs(
    config: DiscogsConfig, secrets: Secrets
) -> tuple[DiscogsSource, JsonReleaseCache]:
    return (
        DiscogsSource(config, secrets.discogs_token),
        JsonReleaseCache(config.cache_path, config.usernames),
    )
