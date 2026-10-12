"""The collection a process reads, built from its config, and the durations
report: what was observed against what Discogs publishes."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from ..clock import utc_now
from ..config import DiscogsConfig, MusicBrainzConfig, Secrets
from .cache import JsonReleaseCache, load_or_fetch_collection, release_cache_path
from .collection import Collection
from .discogs import DiscogsSource
from .durations import DurationCache, build_report, duration_cache_path, format_report
from .live import LiveCollection
from .musicbrainz import MusicBrainzSource
from .source import AsPublished
from .works import WorkCache, WorkLearning, work_cache_path


async def build_collection(
    config: DiscogsConfig,
    musicbrainz: MusicBrainzConfig,
    cache_dir: Path,
    secrets: Secrets,
) -> tuple[Collection, DiscogsSource]:
    """The collection and the source it was fetched from. The source paces
    every request under the one token, so anything else fetched from Discogs
    goes through it. The works behind the tracklists are learned only where
    ``[musicbrainz]`` is on."""
    source, release_cache = _discogs(config, cache_dir, secrets)
    fetched = await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.cache_ttl_hours
    )
    collection = LiveCollection(
        fetched.published,
        source=source,
        release_cache=release_cache,
        duration_cache=DurationCache(duration_cache_path(cache_dir)),
        config=config,
        cache_age_s=fetched.age_s,
        works=_work_learning(musicbrainz, cache_dir) if musicbrainz.enabled else None,
    )
    return collection, source


def _work_learning(config: MusicBrainzConfig, cache_dir: Path) -> WorkLearning:
    return WorkLearning(
        WorkCache(work_cache_path(cache_dir)),
        MusicBrainzSource(config),
        ttl=timedelta(days=config.cache_ttl_days),
        wall_clock=utc_now,
    )


async def durations_report(
    config: DiscogsConfig, cache_dir: Path, secrets: Secrets
) -> str:
    """The observed durations that disagree with the published ones, as a
    report to act on."""
    published = await fetch_published(config, cache_dir, secrets)
    duration_cache = DurationCache(duration_cache_path(cache_dir))
    return format_report(build_report(published, duration_cache))


async def fetch_published(
    config: DiscogsConfig, cache_dir: Path, secrets: Secrets
) -> AsPublished:
    source, release_cache = _discogs(config, cache_dir, secrets)
    fetched = await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.cache_ttl_hours
    )
    return fetched.published


def _discogs(
    config: DiscogsConfig, cache_dir: Path, secrets: Secrets
) -> tuple[DiscogsSource, JsonReleaseCache]:
    return (
        DiscogsSource(config, secrets.discogs_token),
        JsonReleaseCache(release_cache_path(cache_dir), config.usernames),
    )
