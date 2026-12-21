"""Re-run the resolver and acceptance over a journal's recorded answers.

Usage:
    uv run python scripts/debug/refind.py <journal.jsonl> [--collection cache.json]

The releases come from the collection cache plus the tracklists the journal
itself holds, so a record no longer in the cache still replays.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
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
from now_spinning.collection.cache import read_fetched, release_cache_path
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.reader import overlaid_from
from now_spinning.collection.release import Release, TrackRef, by_id, releases_in
from now_spinning.config import Config
from now_spinning.identify import identifications_in
from now_spinning.identify.identification import Identification
from now_spinning.journal.entries import (
    GapArbitrating,
    GapContinued,
    GapDropped,
    GapSettled,
    IdentifyReturned,
    PlayheadAssumed,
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
    # As the album session does, while the music after a held gap is presumed
    # the next track, an answer is ranked against that track.
    boundary_presumed = False
    for line in journal_lines:
        match line.entry:
            case PlayheadSeeded() as seeded:
                tracked = _Tracked(
                    seeded.release_id,
                    seeded.position,
                    release_confirmed=seeded.release_confirmed or False,
                )
            case PlayheadResume(
                release_id=int() as release_id, position=str() as position
            ):
                tracked = _Tracked(
                    release_id,
                    position,
                    release_confirmed=tracked is not None and tracked.release_confirmed,
                )
            case GapArbitrating(presumed_rest=presumed_rest):
                # A journal from before presumed_rest was recorded counts every
                # held gap a boundary.
                boundary_presumed = presumed_rest is not True
            case GapContinued() | GapSettled() | GapDropped():
                boundary_presumed = False
            case PlayheadAssumed() as assumed if tracked is not None:
                tracked = replace(
                    tracked,
                    position=assumed.position,
                    identified_position=tracked.identified_position or tracked.position,
                )
            case PlayheadReset():
                tracked = None
                boundary_presumed = False
            case IdentifyReturned(raw=raw):
                now_playing = _tracked_playhead(tracked, releases)
                print(
                    _judged(
                        line.t,
                        identifications_in(raw),
                        collection,
                        config,
                        now_playing,
                        _preferred_track_ref(
                            now_playing, boundary_presumed=boundary_presumed
                        ),
                    )
                )
            case _:
                pass
    return 0


def _releases(
    collection_path: Path | None, config: Config, journal_lines: list[Line]
) -> tuple[Release, ...]:
    """The collection cache plus the journal's tracklists it lacks, overlaid
    as the process overlays them."""
    cache_path = collection_path or release_cache_path(config.cache_dir)
    releases = list(read_fetched(cache_path).published) if cache_path.exists() else []
    known = {release.discogs_id for release in releases}
    releases += [
        release
        for release in releases_in(journal_lines).values()
        if release.discogs_id not in known
    ]
    return overlaid_from(config.cache_dir, releases, works=config.musicbrainz.enabled)


def _print_preamble(releases: Sequence[Release], journal_lines: list[Line]) -> None:
    print(f"{len(releases)} releases, {len(journal_lines)} journal entries")
    if not any(track.artists for release in releases for track in release.tracks):
        print(
            "note: no track credits in these tracklists, so a weak identification "
            "is judged on the release credit alone"
        )
    print(
        "note: each answer is ranked against the track the journal's playhead "
        "held before it, or the next one while a gap is presumed a boundary, "
        "and judged against the track held, which constrains weak acceptance"
    )
    print()


def _judged(
    t: float,
    identifications: tuple[Identification, ...],
    collection: InMemoryCollection,
    config: Config,
    now_playing: NowPlaying | None,
    preferred_track_ref: TrackRef | None,
) -> str:
    """One answer's line: what the identifier named, and what the resolver
    and acceptance made of it."""
    if not identifications:
        return f"{t:8.1f}  (no identifications)"
    resolution = best_resolution(
        collection,
        identifications,
        config.discogs.min_title_similarity,
        config.identify,
        preferred_track_ref,
    )
    top_identification = identifications[0]
    head = (
        f"{t:8.1f}  c={top_identification.confidence!s:<5} "
        f"{top_identification.title[:34]!r:36}"
    )
    # As the identify scheduler does, an answer no release could stand for is
    # judged on the identifier's first identification alone.
    identification, readings = (
        (top_identification, None)
        if resolution is None
        else (resolution.identification, resolution.readings)
    )
    acceptance = accept(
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
    listed = (
        "no reading that could stand"
        if readings is None
        else " | ".join(
            f"{reading.release.title[:24]} {reading.track.position}"
            for reading in readings.all
        )
    )
    return f"{head} -> {_acceptance_label(acceptance):9} {listed}"


def _acceptance_label(acceptance: Acceptance) -> str:
    return (
        "ACCEPTED"
        if isinstance(acceptance, Accepted)
        else "HELD"
        if isinstance(acceptance, NotInCollection)
        else "REJECTED"
    )


@dataclass(frozen=True)
class _Tracked:
    release_id: int
    position: str
    release_confirmed: bool
    identified_position: str | None = None


def _tracked_playhead(
    tracked: _Tracked | None, releases: Sequence[Release]
) -> NowPlaying | None:
    if tracked is None:
        return None
    release = by_id(releases, tracked.release_id)
    if release is None:
        return None
    track = release.track_at(tracked.position)
    # Acceptance never reads the start, so it is left at zero.
    return (
        None
        if track is None
        else NowPlaying(
            release=release,
            track=track,
            started_at=0.0,
            release_confirmed=tracked.release_confirmed,
            identified_track=None
            if tracked.identified_position is None
            else release.track_at(tracked.identified_position),
        )
    )


def _preferred_track_ref(
    now_playing: NowPlaying | None, *, boundary_presumed: bool
) -> TrackRef | None:
    if now_playing is None:
        return None
    track_ref = now_playing.track_ref
    return track_ref.successor() if boundary_presumed else track_ref


if __name__ == "__main__":
    sys.exit(main())
