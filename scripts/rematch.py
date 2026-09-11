"""Re-run matching over a journal's recorded answers, as the code stands now.

Usage:
    uv run python scripts/rematch.py <journal.jsonl> [--collection cache.json]

Every identification a session received is in its journal, so what the
collection would make of those answers today can be asked without a turntable,
a network, or the record. Which is the question behind every change to
matching or acceptance: does this fix the session it was meant to fix, and does
it still answer the sessions that already worked?

The releases come from the collection cache (the config's by default, or one
named with --collection); the answers come from the journal. Each is matched
and weighed exactly as a session weighs it, and printed with the verdict and
the readings that survived. A journal carries the tracklists it played against
too, so a session whose record is no longer in the cache still replays.

This is not the example replay. That drives the whole pipeline over a recorded
session and asserts on the events; this asks one layer one question, and
answers it for a journal nobody has turned into an example.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, cast

from now_spinning.analyze.acceptance import Accepted, NotInCollection, verdict_for
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.collection.collection import InMemoryCollection, Matches
from now_spinning.collection.release import Release, from_entry
from now_spinning.config import Config, load_config
from now_spinning.identify.acrcloud import parse_response
from now_spinning.identify.identification import Identification
from now_spinning.identify.scheduler import IdentifyAnswer


def _releases_from_cache(path: Path) -> list[Release]:
    payload: Any = json.loads(path.read_text(encoding="utf-8"))
    listed: Any = (
        cast("dict[str, Any]", payload).get("releases", payload)
        if isinstance(payload, dict)
        else payload
    )
    releases = cast("list[dict[str, Any]]", listed)
    return [from_entry(_as_entry(release)) for release in releases]


def _as_entry(release: dict[str, Any]) -> dict[str, Any]:
    """The cache's shape as `from_entry` wants it; the two differ by a key."""
    tracks: Any = release.get("tracks", release.get("tracklist", []))
    return {**release, "tracklist": tracks}


def _releases_from_journal(entries: list[dict[str, Any]]) -> list[Release]:
    """The tracklists the session itself played against."""
    seen: dict[int, Release] = {}
    for entry in entries:
        if entry.get("kind") == "collection.release":
            release = from_entry(entry)
            seen[release.discogs_id] = release
    return list(seen.values())


def _best(
    collection: InMemoryCollection,
    candidates: tuple[Identification, ...],
    threshold: float,
) -> tuple[Identification, Matches] | None:
    """What the identify task would resolve these candidates to."""
    best: tuple[Identification, Matches] | None = None
    for candidate in candidates:
        matches = collection.match(candidate, threshold)
        if not matches:
            continue
        if best is None or (matches[0].similarity, candidate.confidence or 0.0) > (
            best[1][0].similarity,
            best[0].confidence or 0.0,
        ):
            best = (candidate, matches)
    return best


def _seeded_playhead(
    seed: dict[str, Any] | None, releases: list[Release]
) -> NowPlaying | None:
    """Where the session's playhead stood, from the seed it journaled.

    Acceptance holds a weak match to the track beside the needle and to a
    lower credit bar, so judging every answer with no playhead would reject
    matches the session accepted and answer only half of "does this fix that
    session, and do the ones that worked still work". Only the position is
    read: the reachability rule and the credit bar are both about which track
    it is, so the moment it started is left at zero.
    """
    if seed is None:
        return None
    release = next(
        (r for r in releases if r.discogs_id == seed.get("release_id")), None
    )
    if release is None:
        return None
    track = next(
        (t for t in release.tracks if t.position == seed.get("position")), None
    )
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

    # Every verdict journals its own reason, and a journal is a logger when no
    # file is open, so the reasons arrive as log lines beside the verdicts.
    logging.basicConfig(
        level=logging.DEBUG, format="          %(message)s", stream=sys.stdout
    )
    config = load_config(args.config) if args.config else Config()
    entries: list[dict[str, Any]] = [
        json.loads(line)
        for line in args.journal.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    cache = args.collection or config.discogs.cache_path
    releases = _releases_from_cache(cache) if cache.exists() else []
    # The journal's own tracklists fill in a record the cache has since lost,
    # and are what a session actually matched against.
    known = {r.discogs_id for r in releases}
    releases += [
        r for r in _releases_from_journal(entries) if r.discogs_id not in known
    ]
    collection = InMemoryCollection(releases)
    print(f"{len(releases)} releases, {len(entries)} journal entries")
    if not any(track.artists for r in releases for track in r.tracks):
        # A journal written before track credits were fetched carries none, so
        # the credit veto has only the release credit to go on and drops weak
        # matches the session itself accepted. Say so rather than let the
        # replay read as a regression.
        print(
            "note: no track credits in these tracklists, so weak matches are "
            "judged on the release credit alone"
        )
    print(
        "note: each answer is judged against the playhead the journal had "
        "seeded before it, which is what constrains a weak match"
    )
    print()

    seed: dict[str, Any] | None = None
    for entry in entries:
        # The seed the session had when this answer arrived, journaled before
        # it, and forgotten where the session forgot it.
        if entry.get("kind") == "playhead.seeded":
            seed = entry
            continue
        if entry.get("kind") == "playhead.reset":
            seed = None
            continue
        if entry.get("kind") != "identify.response":
            continue
        candidates = parse_response(entry.get("raw", {}))
        t = entry.get("t", 0.0)
        if not candidates:
            print(f"{t:8.1f}  (no result)")
            continue
        resolved = _best(collection, candidates, config.discogs.min_match_ratio)
        top = candidates[0]
        head = f"{t:8.1f}  c={top.confidence!s:<5} {top.title[:34]!r:36}"
        if resolved is None:
            print(f"{head} -> no collection match")
            continue
        ident, matches = resolved
        verdict = verdict_for(
            IdentifyAnswer(
                ident=ident,
                resolved=matches,
                candidates=candidates,
                attempt=0,
                captured_at=0.0,
                clip_s=config.audio.clip_s,
            ),
            config=config.identify,
            playhead=_seeded_playhead(seed, releases),
        )
        readings = " | ".join(
            f"{m.release.title[:24]} {m.track.position}" for m in matches
        )
        name = (
            "ACCEPTED"
            if isinstance(verdict, Accepted)
            else "HELD"
            if isinstance(verdict, NotInCollection)
            else "REJECTED"
        )
        print(f"{head} -> {name:9} {readings}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
