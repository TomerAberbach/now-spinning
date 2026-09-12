"""The line a listen leaves in the history, and the correction that rewrites it.

One track played, from its anchored start to where its music stopped. The
line records how long the track ran and the duration the release
publishes, and no verdict on either: a threshold written in would be wrong
for every session already recorded, so what counts as having listened is
the reader's to decide.

A listen can be corrected after it is written, because an identification
can settle after the track it names has ended. The correction rewrites the
line rather than appending a second one, so a reader sees one listen.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .files import SCHEMA, append, path_for, release_field, replace_line, stamp

KIND = "listen"


@dataclass(frozen=True)
class Identity:
    """What a listen is of, once something has named it."""

    release_id: int
    artist: str
    release_title: str
    side: str
    position: str
    index: int
    title: str
    duration_ms: int | None
    # Whether the identifier confirmed the track, as against the local
    # playhead advancing onto it from the tracklist.
    fingerprint: bool
    match_similarity: float | None


@dataclass(frozen=True)
class Listen:
    """A track played through to a moment: what one line records."""

    started_at: datetime
    ended_at: datetime
    identity: Identity | None
    # The start came from a re-identification rather than from a detected
    # gap: a segue the overrun check caught, or an arbitration.
    corrected: bool
    # This was the side's last track, played out.
    ended_side: bool

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


def write(directory: Path, listen: Listen) -> Path:
    """Record one track played, in the month it started."""
    return append(directory, _line(listen), at=listen.started_at)


def correct(directory: Path, old: Listen, new: Listen) -> tuple[Path, bool]:
    """Rewrite a listen already on disk, and report whether it was there.

    The line is found again by its text, in a file that has grown since, so
    it is spelled exactly as it was appended.
    """
    path = path_for(directory, old.started_at)
    found = replace_line(path, json.dumps(_line(old)), json.dumps(_line(new)))
    return path, found


def _line(listen: Listen) -> dict[str, Any]:
    identity = listen.identity
    return {
        "v": SCHEMA,
        "kind": KIND,
        "started_at": stamp(listen.started_at),
        "ended_at": stamp(listen.ended_at),
        "release": identity and release(identity),
        "track": identity
        and {
            "side": identity.side,
            "position": identity.position,
            "index": identity.index,
            "title": identity.title,
            "duration_ms": identity.duration_ms,
        },
        "anchored_by": identity
        and ("fingerprint" if identity.fingerprint else "tracklist"),
        "match_similarity": identity and identity.match_similarity,
        "corrected": listen.corrected,
        "ended_side": listen.ended_side,
    }


def release(identity: Identity) -> dict[str, Any]:
    """The record a listen or a playback is of, spelled the way every line
    spells one."""
    return release_field(identity.release_id, identity.artist, identity.release_title)
