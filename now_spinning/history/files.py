from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, BinaryIO, cast

from ..files import fsync_directory, replace_durably


def append(directory: Path, line: dict[str, Any], *, at: datetime) -> Path:
    path = path_for(directory, at)
    path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not path.exists()
    with path.open("a+b") as handle:
        # A pulled plug can leave the last line torn, with no newline. This
        # line starts on its own, so only the torn one fails to parse.
        torn = handle.tell() > 0 and _last_byte(handle) != b"\n"
        handle.write((b"\n" if torn else b"") + f"{json.dumps(line)}\n".encode())
        handle.flush()
        os.fsync(handle.fileno())
    if new_file:
        # The line is durable, but until the directory is too a power loss
        # can leave the month's file without a name.
        fsync_directory(path.parent)
    return path


def _last_byte(handle: BinaryIO) -> bytes:
    handle.seek(-1, os.SEEK_END)
    return handle.read(1)


def path_for(directory: Path, at: datetime) -> Path:
    return directory / f"{at.strftime('%Y-%m')}.jsonl"


def replace_line(
    path: Path, matches: Callable[[dict[str, Any]], bool], new: dict[str, Any]
) -> bool:
    """Replace the last line ``matches`` accepts with ``new``. The scan runs from
    the end, since a line is corrected while it is among the newest."""
    if not path.exists():
        return False
    texts = path.read_text(encoding="utf-8").splitlines()
    for index in range(len(texts) - 1, -1, -1):
        line = _parsed(texts[index])
        if line is not None and matches(line):
            texts[index] = json.dumps(new)
            replace_durably(path, "".join(f"{text}\n" for text in texts))
            return True
    return False


def month_files(directory: Path) -> list[Path]:
    return sorted(directory.glob(_MONTH_FILES)) if directory.is_dir() else []


def is_month_file_name(name: str) -> bool:
    """False for a name that would leave the history's directory."""
    return "/" not in name and fnmatchcase(name, _MONTH_FILES)


_MONTH_FILES = "*.jsonl"


def documents(path: Path) -> Iterator[dict[str, Any]]:
    for text in path.read_text(encoding="utf-8").splitlines():
        line = _parsed(text)
        if line is not None:
            yield line


def _parsed(text: str) -> dict[str, Any] | None:
    try:
        line = json.loads(text)
    except json.JSONDecodeError:
        # A pulled plug leaves a torn line.
        return None
    return cast("dict[str, Any]", line) if isinstance(line, dict) else None
