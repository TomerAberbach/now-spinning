"""The line a fact leaves in the history.

What was said at the end of a side is part of the account of the session,
and it is also the only thing that stops the same sentence being said every
time a record goes on: a fact repeats until something remembers it was
already told.

The line records the shape and the group rather than the sentence alone.
The sentence is what someone read; the shape and the group are what the
ranking needs back, and a catalog whose wording changes must not look like
a different fact to the thing avoiding repeats.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..collection.release import Release
from .files import SCHEMA, append, release_field, stamp

KIND = "fact"


def write(
    directory: Path,
    release: Release,
    *,
    text: str,
    shape: str,
    group: str,
    at: datetime,
) -> Path:
    """Record what a side ending was said to be worth."""
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": KIND,
            "started_at": stamp(at),
            "release": release_field(release.discogs_id, release.artist, release.title),
            "fact": {"text": text, "shape": shape, "group": group},
        },
        at=at,
    )
