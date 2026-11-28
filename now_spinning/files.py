from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from . import journal
from .journal import entries


def as_object(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def as_array(value: Any) -> list[Any]:
    return cast("list[Any]", value) if isinstance(value, list) else []


def integer(value: Any) -> int | None:
    """``value`` where it is an integer, which a JSON ``true`` is not."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def number(value: Any) -> float | None:
    """``value`` where it is a number, which a JSON ``true`` is not."""
    return value if isinstance(value, float) else integer(value)


def text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def moment(value: Any) -> datetime | None:
    """The ISO 8601 moment ``value`` holds, read as UTC where it states no
    offset, or None where it holds none."""
    if not isinstance(value, str):
        return None
    try:
        return utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def stamp(at: datetime) -> str:
    return utc(at).isoformat().replace("+00:00", "Z")


def utc(at: datetime) -> datetime:
    """``at`` in UTC, read as UTC where it states no offset."""
    return at.astimezone(UTC) if at.tzinfo is not None else at.replace(tzinfo=UTC)


class CacheFile:
    """A JSON file kept between processes. A write that fails is journaled
    once, and the cache goes on in memory until a write succeeds again."""

    def __init__(self, path: Path):
        self.path = path
        self._unwritable = False

    def read(self) -> object | None:
        return read_json(self.path)

    def write(self, payload: object) -> None:
        try:
            write_json(self.path, payload)
        except OSError as error:
            if not self._unwritable:
                journal.write(entries.CacheUnwritable.of(error, path=str(self.path)))
            self._unwritable = True
            return
        if self._unwritable:
            journal.write(entries.CacheWritable(path=str(self.path)))
            self._unwritable = False


def read_json(path: Path) -> object | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


Version = tuple[int, int, int]


def version(path: Path) -> Version | None:
    """Moves whenever the file at ``path`` is replaced or written to. None where
    there is no file."""
    try:
        status = path.stat()
    except OSError:
        return None
    return (status.st_ino, status.st_size, status.st_mtime_ns)


def write_json(path: Path, payload: object) -> None:
    replace_durably(path, json.dumps(payload, indent=2))


def replace_durably(path: Path, contents: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.new")
    with temp.open("wb") as handle:
        handle.write(contents.encode() if isinstance(contents, str) else contents)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    # Without this the new contents are durable but the name may still point
    # at the old ones after a power loss.
    fsync_directory(path.parent)


def fsync_directory(directory: Path) -> None:
    handle = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)
