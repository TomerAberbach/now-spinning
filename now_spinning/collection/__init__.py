"""The collection a process reads, built from its config, and the durations
report: what was observed against what Discogs publishes."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from ..clock import utc_now
from ..config import DiscogsConfig, MusicBrainzConfig, Secrets
from .cache import (
    Fetched,
    JsonReleaseCache,
    load_or_fetch_collection,
    release_cache_path,
)
from .collection import Collection
from .discogs import DiscogsSource
from .durations import DurationCache, build_report, duration_cache_path, format_report
from .live import LiveCollection
from .musicbrainz import MusicBrainzSource
from .pacing import Pacer
from .works import WorkCache, WorkLearning, work_cache_path


async def build_collection(
    config: DiscogsConfig,
    musicbrainz: MusicBrainzConfig,
    cache_dir: Path,
    secrets: Secrets,
    *,
    musicbrainz_pacer: Pacer,
) -> tuple[Collection, DiscogsSource]:
    """The collection and the source it was fetched from. The source paces
    every request under the one token, so anything else fetched from Discogs
    goes through it. The works behind the tracklists are learned only where
    ``[musicbrainz]`` is on, under ``musicbrainz_pacer``."""
    source, release_cache, fetched = await _load_or_fetch(config, cache_dir, secrets)
    collection = LiveCollection(
        fetched,
        source=source,
        release_cache=release_cache,
        duration_cache=DurationCache(duration_cache_path(cache_dir)),
        config=config,
        works=(
            _work_learning(musicbrainz, cache_dir, musicbrainz_pacer)
            if musicbrainz.enabled
            else None
        ),
    )
    return collection, source


def _work_learning(
    config: MusicBrainzConfig, cache_dir: Path, pacer: Pacer
) -> WorkLearning:
    return WorkLearning(
        WorkCache(work_cache_path(cache_dir)),
        MusicBrainzSource(config, pacer=pacer),
        ttl=timedelta(days=config.cache_ttl_days),
        wall_clock=utc_now,
    )


async def durations_report(
    config: DiscogsConfig, cache_dir: Path, secrets: Secrets
) -> str:
    """The observed durations that disagree with the published ones, as a
    report to act on."""
    _, _, fetched = await _load_or_fetch(config, cache_dir, secrets)
    duration_cache = DurationCache(duration_cache_path(cache_dir))
    return format_report(build_report(fetched.published, duration_cache))


async def _load_or_fetch(
    config: DiscogsConfig, cache_dir: Path, secrets: Secrets
) -> tuple[DiscogsSource, JsonReleaseCache, Fetched]:
    source = DiscogsSource(config, secrets.discogs_token)
    release_cache = JsonReleaseCache(release_cache_path(cache_dir), config.usernames)
    fetched = await load_or_fetch_collection(
        source, release_cache, ttl_hours=config.cache_ttl_hours
    )
    return source, release_cache, fetched
