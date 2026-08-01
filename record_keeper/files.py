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
        os.fsync(handle.fileno())
    os.replace(temp, path)
