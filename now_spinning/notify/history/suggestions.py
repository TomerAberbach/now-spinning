"""The line a suggestion leaves in the history.

What was suggested is part of the account of what was listened to: it is
what the ranking said at a moment, and whether the record went on next is
answered by the listens beside it. It is also what stops the same record
being suggested every night, since a suggestion nobody took is the only
trace that it was ever made.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ...collection.release import Release
from .files import SCHEMA, append, stamp


def write(
    directory: Path,
    suggested: Release,
    *,
    after: Release | None,
    at: datetime,
) -> Path:
    """Record that ``suggested`` was put forward, and what followed."""
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": "suggestion",
            "started_at": stamp(at),
            "release": _named(suggested),
            "after": _named(after),
        },
        at=at,
    )


def _named(release: Release | None) -> dict[str, object] | None:
    if release is None:
        return None
    return {
        "discogs_id": release.discogs_id,
        "artist": release.artist,
        "title": release.title,
    }
