"""Reading a listening history back.

What the archive amounts to, for whoever asks it a question: when each
record was last played, and how far back the account itself goes. A
recommendation needs both, because a record with no line at all is not one
that was never played. It is one nothing was watching, and how much that
says depends on whether the history is a week old or a year.

Everything the file format knows is here and in :mod:`.sink`. A caller
receives a :class:`History` and never a line.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, cast


@dataclass(frozen=True)
class Played:
    """What the history has to say about one record."""

    listens: int
    last_at: datetime


@dataclass(frozen=True)
class History:
    """A whole listening history, as the questions asked of it.

    ``began_at`` is the first moment the history recorded anything, which
    is the moment before which it knows nothing. A record missing from
    ``records`` was last played at some unknown moment before then, or
    never.
    """

    began_at: datetime | None = None
    records: Mapping[int, Played] = field(default_factory=lambda: {})
    # When each record was last put forward as the one to play next, whether
    # or not anyone took the suggestion.
    suggested: Mapping[int, datetime] = field(default_factory=lambda: {})

    def last_played(self, release_id: int) -> datetime | None:
        """When a record was last played, where the history saw it."""
        played = self.records.get(release_id)
        return played.last_at if played else None

    def last_suggested(self, release_id: int) -> datetime | None:
        """When a record was last suggested, where it was."""
        return self.suggested.get(release_id)


def read(directory: Path) -> History:
    """Every line the history holds, as the two answers taken from them.

    A directory that does not exist is an empty history rather than an
    error, because a session that has not written one yet is the ordinary
    case on a fresh install.
    """
    began_at: datetime | None = None
    listens: dict[int, int] = {}
    last: dict[int, datetime] = {}
    suggested: dict[int, datetime] = {}
    for line in _lines(directory):
        started_at = _moment(line.get("started_at"))
        if started_at is None:
            continue
        if began_at is None or started_at < began_at:
            began_at = started_at
        release_id = _release_id(line)
        if release_id is None:
            continue
        kind = line.get("kind")
        if kind == "suggestion":
            suggested[release_id] = max(
                started_at, suggested.get(release_id, started_at)
            )
        elif kind == "listen":
            listens[release_id] = listens.get(release_id, 0) + 1
            last[release_id] = max(started_at, last.get(release_id, started_at))
    return History(
        began_at=began_at,
        records={
            release_id: Played(listens=count, last_at=last[release_id])
            for release_id, count in listens.items()
        },
        suggested=suggested,
    )


def _lines(directory: Path) -> Iterator[dict[str, Any]]:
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


def _release_id(line: dict[str, Any]) -> int | None:
    """Which record a line is about, where anything identified it."""
    release = line.get("release")
    if not isinstance(release, dict):
        return None
    release_id = cast("dict[str, Any]", release).get("discogs_id")
    return release_id if isinstance(release_id, int) else None


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
