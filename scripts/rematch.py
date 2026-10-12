"""Re-run matching and acceptance over a journal's recorded answers.

Usage:
    uv run python scripts/rematch.py <journal.jsonl> [--collection cache.json]

The releases come from the collection cache plus the tracklists the journal
itself holds, so a record no longer in the cache still replays.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from install_args import install_config

from now_spinning.analyze.acceptance import (
    Acceptance,
    Accepted,
    NotInCollection,
    accept,
)
from now_spinning.analyze.identify_scheduler import Identified
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.analyze.resolve import best_resolution
from now_spinning.collection.cache import read_cache, release_cache_path
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.durations import DurationCache, duration_cache_path
from now_spinning.collection.live import overlaid
from now_spinning.collection.release import Release, release_of
from now_spinning.collection.works import WorkCache, work_cache_path
from now_spinning.config import Config
from now_spinning.identify.acrcloud import parse_response
from now_spinning.identify.identification import Identification
from now_spinning.journal.entries import (
    CollectionRelease,
    IdentifyResponse,
    PlayheadReset,
    PlayheadResume,
    PlayheadSeeded,
)
from now_spinning.journal.reader import Line, lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--collection", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG, format="          %(message)s", stream=sys.stdout
    )
    config = install_config(args.config)
    journal_lines = list(lines(args.journal))
    releases = _releases(args.collection, config, journal_lines)
    collection = InMemoryCollection(releases)
    _print_preamble(releases, journal_lines)

    tracked: _Tracked | None = None
    for line in journal_lines:
        match line.entry:
            case PlayheadSeeded(release_id=release_id, position=position):
                tracked = _Tracked(release_id, position)
            case PlayheadResume(
                release_id=int() as release_id, position=str() as position
            ):
                tracked = _Tracked(release_id, position)
            case PlayheadReset():
                tracked = None
            case IdentifyResponse(raw=raw):
                print(
                    _judged(
                        line.t,
                        parse_response(raw),
                        collection,
                        config,
                        _tracked_playhead(tracked, releases),
                    )
                )
            case _:
                pass
    return 0


def _releases(
    collection_path: Path | None, config: Config, journal_lines: list[Line]
) -> tuple[Release, ...]:
    """The collection cache plus the journal's tracklists it lacks, overlaid as
    the process overlays them."""
    cache_path = collection_path or release_cache_path(config.cache_dir)
    releases = read_cache(cache_path) if cache_path.exists() else []
    known = {release.discogs_id for release in releases}
    releases += [
        release
        for release in _releases_from_journal(journal_lines)
        if release.discogs_id not in known
    ]
    return overlaid(
        releases,
        DurationCache(duration_cache_path(config.cache_dir)),
        WorkCache(work_cache_path(config.cache_dir)),
    )


def _print_preamble(releases: Sequence[Release], journal_lines: list[Line]) -> None:
    print(f"{len(releases)} releases, {len(journal_lines)} journal entries")
    if not any(track.artists for release in releases for track in release.tracks):
        print(
            "note: no track credits in these tracklists, so weak matches are "
            "judged on the release credit alone"
        )
    print(
        "note: each answer is ranked and judged against the track the "
        "journal's playhead held before it, which breaks ties and constrains a "
        "weak match"
    )
    print()


def _judged(
    t: float,
    identifications: tuple[Identification, ...],
    collection: InMemoryCollection,
    config: Config,
    now_playing: NowPlaying | None,
) -> str:
    """One answer's line: what the identifier named, and what matching and
    acceptance made of it."""
    if not identifications:
        return f"{t:8.1f}  (no result)"
    resolution = best_resolution(
        collection,
        identifications,
        config.discogs.min_match_ratio,
        None if now_playing is None else now_playing.track_ref,
    )
    top_identification = identifications[0]
    head = (
        f"{t:8.1f}  c={top_identification.confidence!s:<5} "
        f"{top_identification.title[:34]!r:36}"
    )
    if resolution is None:
        return f"{head} -> no collection match"
    identification, readings = resolution.identification, resolution.readings
    verdict = accept(
        Identified(
            identification=identification,
            readings=readings,
            identifications=identifications,
            captured_at=0.0,
            clip_s=config.audio.min_clip_s,
        ),
        identify_config=config.identify,
        now_playing=now_playing,
    )
    listed = " | ".join(
        f"{reading.release.title[:24]} {reading.track.position}"
        for reading in readings.all
    )
    return f"{head} -> {_verdict_label(verdict):9} {listed}"


def _verdict_label(verdict: Acceptance) -> str:
    return (
        "ACCEPTED"
        if isinstance(verdict, Accepted)
        else "HELD"
        if isinstance(verdict, NotInCollection)
        else "REJECTED"
    )


def _releases_from_journal(journal_lines: list[Line]) -> list[Release]:
    releases_by_id: dict[int, Release] = {}
    for line in journal_lines:
        if isinstance(line.entry, CollectionRelease):
            release = release_of(line.entry)
            releases_by_id[release.discogs_id] = release
    return list(releases_by_id.values())


@dataclass(frozen=True)
class _Tracked:
    release_id: int
    position: str


def _tracked_playhead(
    tracked: _Tracked | None, releases: Sequence[Release]
) -> NowPlaying | None:
    if tracked is None:
        return None
    release = next(
        (release for release in releases if release.discogs_id == tracked.release_id),
        None,
    )
    if release is None:
        return None
    track = next(
        (track for track in release.tracks if track.position == tracked.position),
        None,
    )
    # Acceptance reads the position alone, so the start is left at zero.
    return (
        None
        if track is None
        else NowPlaying(release=release, track=track, started_at=0.0)
    )


if __name__ == "__main__":
    sys.exit(main())
