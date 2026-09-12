"""Where a history line goes, and how it gets there.

The mechanics every kind of line shares: one file per month, appended and
fsynced a line at a time, and the rare correction rewritten through a
temporary file renamed over the original.

Appending is what keeps a pulled plug cheap: the file is whatever it was
plus however much of the new line reached the card, so a reader discards a
torn last line and loses one track rather than the archive.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from ..files import replace_durably

# The line format's version, carried on every line. Bumped only when a field
# changes meaning. A new field is additive and a reader skips what it doesn't
# know.
SCHEMA = 1


def stamp(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def release_field(discogs_id: int, artist: str, title: str) -> dict[str, Any]:
    """Which record a line is about, spelled the one way every kind of line
    spells it, so a reader can find the record on any of them."""
    return {"discogs_id": discogs_id, "artist": artist, "title": title}


def release_id_of(line: dict[str, Any]) -> int | None:
    """Which record a line is about, where anything identified it."""
    release = line.get("release")
    if not isinstance(release, dict):
        return None
    discogs_id = cast("dict[str, Any]", release).get("discogs_id")
    return discogs_id if isinstance(discogs_id, int) else None


def path_for(directory: Path, at: datetime) -> Path:
    """The file a moment belongs in: one per month."""
    return directory / f"{at.strftime('%Y-%m')}.jsonl"


def append(directory: Path, line: dict[str, Any], *, at: datetime) -> Path:
    """Add one line to the month ``at`` falls in, durably."""
    path = path_for(directory, at)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{json.dumps(line)}\n")
        handle.flush()
        os.fsync(handle.fileno())
    return path


def replace_line(path: Path, old: str, new: str) -> bool:
    """Swap one line for another, and report whether it was there.

    A line changes length when its track does, so the file is rewritten
    beside itself and renamed over, the way every other file here is
    replaced. Only an in-place overwrite of a growing file lets a pulled plug
    tear lines that were already safe, and a correction is rare enough that
    rewriting the month costs nothing worth saving.
    """
    if not path.exists():
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        lines[lines.index(old)] = new
    except ValueError:
        return False
    replace_durably(path, "".join(f"{line}\n" for line in lines))
    return True


def lines(directory: Path) -> Iterator[dict[str, Any]]:
    """Every line of every month, oldest first.

    A line that will not parse is skipped rather than raised on: a pulled
    plug leaves a torn last line, and the archive it sits at the end of is
    still worth reading.
    """
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.jsonl")):
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(line, dict):
                yield line


def moment(value: Any) -> datetime | None:
    """The instant a stamped field names, where it parses."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
