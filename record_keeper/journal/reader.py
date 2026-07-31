"""Read a journal back.

Unknown kinds are yielded like any other: the schema grows, and a reader that
understands three kinds should still get those three out of a journal written
by a later version.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def read(path: str | Path) -> Iterator[dict[str, Any]]:
    """Yield every record in a journal, in file order.

    A truncated final line is skipped rather than raised on: a session killed
    mid-write still has a journal worth reading.
    """
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def of_kind(path: str | Path, *kinds: str) -> list[dict[str, Any]]:
    """Every record of the given kinds, in file order."""
    wanted = set(kinds)
    return [entry for entry in read(path) if entry.get("kind") in wanted]
