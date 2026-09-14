"""The collection a process reads, built from its config, and the durations
report: what was observed against what Discogs publishes."""

from __future__ import annotations

from datetime import timedelta

from ..clock import utc_now
from ..config import DiscogsConfig, MusicBrainzConfig, Secrets
from .cache import JsonReleaseCache, load_or_fetch_collection
from .collection import Collection
from .discogs import DiscogsSource
from .durations import DurationCache, build_report, format_report
from .live import LiveCollection
from .musicbrainz import MusicBrainzSource
from .source import AsPublished
from .works import WorkCache, WorkLearning


async def build_collection(
    config: DiscogsConfig, musicbrainz: MusicBrainzConfig, secrets: Secrets
) -> tuple[Collection, DiscogsSource]:
    """The collection and the source it was fetched from. The source paces
    every request under the one token, so anything else fetched from Discogs
    goes through it. The works behind the tracklists are learned only where
    ``[musicbrainz]`` is on."""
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
        works=_work_learning(musicbrainz) if musicbrainz.enabled else None,
    )
    return collection, source


def _work_learning(config: MusicBrainzConfig) -> WorkLearning:
    return WorkLearning(
        WorkCache(config.cache_path),
        MusicBrainzSource(config),
        ttl=timedelta(days=config.cache_ttl_days),
        wall_clock=utc_now,
    )


async def durations_report(config: DiscogsConfig, secrets: Secrets) -> str:
    """The observed durations that disagree with the published ones, as a
    report to act on."""
    published = await fetch_published(config, secrets)
    duration_cache = DurationCache(config.durations_cache_path)
    return format_report(build_report(published, duration_cache))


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
