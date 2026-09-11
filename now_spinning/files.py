from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, cast


def as_object(value: Any) -> dict[str, Any]:
    """A JSON object as one; anything else as empty."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def as_array(value: Any) -> list[Any]:
    """A JSON array as one; anything else as empty."""
    return cast("list[Any]", value) if isinstance(value, list) else []


def write_json(path: Path, payload: object, *, indent: int = 2) -> None:
    """Serialize ``payload`` to ``path``, replacing it in one step.

    The file is only ever the old contents or the new, never half of either:
    the Pi loses power when its plug is pulled, and a truncate-then-write
    leaves a torn file that only discarding recovers from — at the cost of a
    whole collection fetch, or every duration ever observed.

    """
    replace_durably(path, json.dumps(payload, indent=indent))


def replace_durably(path: Path, text: str) -> None:
    """Write ``text`` to ``path``, replacing it in one step.

    The directory is fsynced after the rename as well as the file before it.
    Without that the new contents are durable but the name still points at the
    old ones, so a session comes back up having lost a write it believed it
    had made.
    """
    temp = path.with_name(f"{path.name}.new")
    with temp.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
