from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from ..files import fsync_directory, replace_durably

SCHEMA = 1


def stamp(at: datetime) -> str:
    return at.isoformat().replace("+00:00", "Z")


def release_field(discogs_id: int, artist: str, title: str) -> dict[str, Any]:
    return {"discogs_id": discogs_id, "artist": artist, "title": title}


def release_id_of(line: dict[str, Any]) -> int | None:
    release = line.get("release")
    if not isinstance(release, dict):
        return None
    discogs_id = cast("dict[str, Any]", release).get("discogs_id")
    return discogs_id if isinstance(discogs_id, int) else None


def path_for(directory: Path, at: datetime) -> Path:
    return directory / f"{at.strftime('%Y-%m')}.jsonl"


def append(directory: Path, line: dict[str, Any], *, at: datetime) -> Path:
    path = path_for(directory, at)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{json.dumps(line)}\n")
        handle.flush()
        os.fsync(handle.fileno())
    if new_file:
        # The line is durable, but until the directory is too a power loss
        # can leave the month's file without a name.
        fsync_directory(path.parent)
    return path


def replace_line(path: Path, old: str, new: str) -> bool:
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
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.jsonl")):
        for text in path.read_text(encoding="utf-8").splitlines():
            try:
                line = json.loads(text)
            except json.JSONDecodeError:
                # A pulled plug leaves a torn last line.
                continue
            if isinstance(line, dict):
                yield line


def moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
