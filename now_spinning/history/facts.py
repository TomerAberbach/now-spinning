from __future__ import annotations

from datetime import datetime
from pathlib import Path

from ..collection.release import Release
from ..files import stamp
from .files import SCHEMA, append, named_release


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
            "release": named_release(release),
            "fact": {"text": text, "shape": shape, "group": group},
        },
        at=at,
    )


KIND = "fact"
