"""Durable writes for the JSON caches on the Pi's SD card.

``write_text`` truncates the file before it writes, so losing power partway
through — the normal way a Pi turns off — leaves a half-written cache behind.
Both caches recover from that by discarding the file, which costs a whole
collection fetch, or every duration ever observed. Writing beside the target
and renaming over it means the file is only ever the old contents or the new.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def write_json(path: Path, payload: object, *, indent: int = 2) -> None:
    """Serialize ``payload`` to ``path``, replacing it in one step."""
    temp = path.with_name(f"{path.name}.new")
    with temp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=indent)
        handle.flush()
        # The rename is atomic, but only orders against data the filesystem
        # already has; without this the metadata can land and the contents not.
        os.fsync(handle.fileno())
    os.replace(temp, path)
