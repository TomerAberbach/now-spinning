from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..collection.release import Release
from .files import SCHEMA, append, release_field, stamp


def write(
    directory: Path,
    suggested_release: Release,
    *,
    after_release: Release | None,
    at: datetime,
) -> Path:
    return append(
        directory,
        {
            "v": SCHEMA,
            "kind": KIND,
            "started_at": stamp(at),
            "release": _named(suggested_release),
            "after": _named(after_release),
        },
        at=at,
    )


KIND = "suggestion"


def _named(release: Release | None) -> dict[str, Any] | None:
    if release is None:
        return None
    return release_field(release.discogs_id, release.artist, release.title)
