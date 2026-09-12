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
from pathlib import Path

from now_spinning.analyze.acceptance import Accepted, NotInCollection, verdict_for
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.analyze.resolve import best_resolution
from now_spinning.analyze.scheduler import Recognized
from now_spinning.collection.cache import read_cache
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, release_of
from now_spinning.config import Config, load_config
from now_spinning.identify.acrcloud import parse_response
from now_spinning.journal.entries import (
    CollectionRelease,
    IdentifyResponse,
    PlayheadReset,
    PlayheadSeeded,
)
from now_spinning.journal.reader import Line, lines


def _releases_from_journal(entries: list[Line]) -> list[Release]:
    seen: dict[int, Release] = {}
    for line in entries:
        if isinstance(line.entry, CollectionRelease):
            release = release_of(line.entry)
            seen[release.discogs_id] = release
    return list(seen.values())


def _seeded_playhead(
    seed: PlayheadSeeded | None, releases: list[Release]
) -> NowPlaying | None:
    if seed is None:
        return None
    release = next((r for r in releases if r.discogs_id == seed.release_id), None)
    if release is None:
        return None
    track = next((t for t in release.tracks if t.position == seed.position), None)
    # Acceptance reads the position alone, so the start is left at zero.
    return (
        None
        if track is None
        else NowPlaying(release=release, track=track, started_at=0.0)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--collection", type=Path, default=None)
    parser.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG, format="          %(message)s", stream=sys.stdout
    )
    config = load_config(args.config) if args.config else Config()
    entries = list(lines(args.journal))

    cache = args.collection or config.discogs.cache_path
    releases = read_cache(cache) if cache.exists() else []
    known = {r.discogs_id for r in releases}
    releases += [
        r for r in _releases_from_journal(entries) if r.discogs_id not in known
    ]
    collection = InMemoryCollection(releases)
    print(f"{len(releases)} releases, {len(entries)} journal entries")
    if not any(track.artists for r in releases for track in r.tracks):
        print(
            "note: no track credits in these tracklists, so weak matches are "
            "judged on the release credit alone"
        )
    print(
        "note: each answer is judged against the playhead the journal had "
        "seeded before it, which is what constrains a weak match"
    )
    print()

    seed: PlayheadSeeded | None = None
    for line in entries:
        match line.entry:
            case PlayheadSeeded():
                seed = line.entry
                continue
            case PlayheadReset():
                seed = None
                continue
            case IdentifyResponse(raw=raw):
                candidates = parse_response(raw)
            case _:
                continue
        t = line.t
        if not candidates:
            print(f"{t:8.1f}  (no result)")
            continue
        resolved = best_resolution(
            collection, candidates, config.discogs.min_match_ratio, None
        )
        top = candidates[0]
        head = f"{t:8.1f}  c={top.confidence!s:<5} {top.title[:34]!r:36}"
        if resolved is None:
            print(f"{head} -> no collection match")
            continue
        ident, readings = resolved.identification, resolved.readings
        verdict = verdict_for(
            Recognized(
                ident=ident,
                readings=readings,
                candidates=candidates,
                attempt=0,
                captured_at=0.0,
                clip_s=config.audio.clip_s,
            ),
            config=config.identify,
            playhead=_seeded_playhead(seed, releases),
        )
        listed = " | ".join(
            f"{m.release.title[:24]} {m.track.position}" for m in readings.all
        )
        name = (
            "ACCEPTED"
            if isinstance(verdict, Accepted)
            else "HELD"
            if isinstance(verdict, NotInCollection)
            else "REJECTED"
        )
        print(f"{head} -> {name:9} {listed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
