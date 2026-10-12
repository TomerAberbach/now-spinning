from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..files import stamp
from .files import SCHEMA, append, path_for, release_field, replace_line


@dataclass(frozen=True)
class Identity:
    release_id: int
    artist: str
    release_title: str
    side: str
    position: str
    index: int
    title: str
    duration_ms: int | None
    fingerprint: bool
    match_similarity: float | None


@dataclass(frozen=True)
class Listen:
    started_at: datetime
    ended_at: datetime
    identity: Identity | None
    corrected: bool
    """The start came from a re-identification, a segue the overrun check caught or an
    arbitration, rather than from a detected gap."""
    ended_side: bool

    @property
    def seconds(self) -> float:
        return (self.ended_at - self.started_at).total_seconds()


def write(directory: Path, listen: Listen) -> Path:
    return append(directory, _line(listen), at=listen.started_at)


def correct(
    directory: Path, old_listen: Listen, new_listen: Listen
) -> tuple[Path, bool]:
    path = path_for(directory, old_listen.started_at)
    # Find the line by when it ran. Its text differs from ``old_listen``'s
    # where an earlier correction failed to write.
    started_at = stamp(old_listen.started_at)
    ended_at = stamp(old_listen.ended_at)
    found = replace_line(
        path,
        lambda line: (
            line.get("kind") == KIND
            and line.get("started_at") == started_at
            and line.get("ended_at") == ended_at
        ),
        _line(new_listen),
    )
    return path, found


def _line(listen: Listen) -> dict[str, Any]:
    identity = listen.identity
    return {
        "v": SCHEMA,
        "kind": KIND,
        "started_at": stamp(listen.started_at),
        "ended_at": stamp(listen.ended_at),
        "release": identity and release_document(identity),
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


KIND = "listen"


def release_document(identity: Identity) -> dict[str, Any]:
    return release_field(identity.release_id, identity.artist, identity.release_title)
