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
    """Every time the history saw one record go on, oldest first.

    One moment per playback, which is a needle drop through to the turntable
    going idle: roughly a side. Not one per listen, though the history holds
    far more of those. A listen is a track, so counting them answers how
    many tracks a record has as much as how often it goes on, and every
    question here is about how often it goes on. Counting listens said a
    six-track record played once had played six times, ranked a twelve-track
    record above it on one play each, and measured the gap since it last
    went on between two tracks of the same side.

    The moments themselves rather than a count and a latest, because when
    in the day a record gets played is a question about all of them.

    ``sides`` splits the same moments by which side was playing, for the
    questions about one face of a record rather than the record: which side
    goes on more often, and how long it has been since the other one did. A
    playback nothing identified a side on is in ``at`` and in no side.
    """

    at: tuple[datetime, ...]
    sides: Mapping[str, tuple[datetime, ...]] = field(default_factory=lambda: {})

    @property
    def playbacks(self) -> int:
        return len(self.at)

    @property
    def last_at(self) -> datetime:
        return self.at[-1]

    def on_side(self, side: str) -> tuple[datetime, ...]:
        """Every time the history saw that side play, oldest first."""
        return self.sides.get(side, ())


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

    def plays(self) -> Iterator[tuple[int, datetime]]:
        """Every playback the history holds, as the record and when it went on."""
        for release_id, played in self.records.items():
            for at in played.at:
                yield release_id, at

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
    played: dict[int, list[datetime]] = {}
    on_side: dict[int, dict[str, list[datetime]]] = {}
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
        elif kind == "playback":
            played.setdefault(release_id, []).append(started_at)
            side = _side(line)
            if side:
                on_side.setdefault(release_id, {}).setdefault(side, []).append(
                    started_at
                )
    return History(
        began_at=began_at,
        records={
            release_id: Played(
                at=tuple(sorted(moments)),
                sides={
                    side: tuple(sorted(at))
                    for side, at in on_side.get(release_id, {}).items()
                },
            )
            for release_id, moments in played.items()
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


def _side(line: dict[str, Any]) -> str | None:
    """Which side a playback was of, where anything named one."""
    side = line.get("side")
    return side if isinstance(side, str) and side else None


def _moment(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
