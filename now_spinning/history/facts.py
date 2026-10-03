from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..collection.release import Release
from .files import SCHEMA, append, release_field, stamp


def write(
    directory: Path,
    release: Release,
    *,
    text: str,
    shape: str,
    group: str,
    at: datetime,
) -> Path:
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


KIND = "fact"
