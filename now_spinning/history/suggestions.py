from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..collection.release import Release
from ..files import stamp
from .files import SCHEMA, append, named_release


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
            "release": named_release(suggested_release),
            "after": named_release(after_release),
        },
        at=at,
    )


KIND = "suggestion"
