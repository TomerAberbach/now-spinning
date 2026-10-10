"""The history's lines as written, every one of them, with no judgment on what
they mean."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..files import as_object, integer, moment
from . import facts, listens, playbacks, suggestions
from .files import documents, release_id_of


@dataclass(frozen=True)
class _Timed:
    started_at: datetime
    ended_at: datetime | None

    @property
    def ends_at(self) -> datetime:
        """``ended_at``, or ``started_at`` where no end was written."""
        return self.ended_at or self.started_at


@dataclass(frozen=True)
class ListenLine(_Timed):
    release_id: int | None
    duration_ms: int | None
    ended_side: bool


@dataclass(frozen=True)
class PlaybackLine(_Timed):
    release_id: int | None
    side: str | None


@dataclass(frozen=True)
class SuggestionLine:
    started_at: datetime
    release_id: int


@dataclass(frozen=True)
class FactLine:
    started_at: datetime
    release_id: int
    shape: str | None
    group: str | None


@dataclass(frozen=True)
class Lines:
    began_at: datetime | None = None
    """The earliest ``started_at`` of any kind."""
    listens: tuple[ListenLine, ...] = ()
    playbacks: tuple[PlaybackLine, ...] = ()
    suggestions: tuple[SuggestionLine, ...] = ()
    facts: tuple[FactLine, ...] = ()


def read_month(path: Path) -> Lines:
    began_at: datetime | None = None
    read: list[_Line] = []
    for document in documents(path):
        started_at = moment(document.get("started_at"))
        if started_at is None:
            continue
        if began_at is None or started_at < began_at:
            began_at = started_at
        line = _line(document, started_at)
        if line is not None:
            read.append(line)
    return Lines(
        began_at=began_at,
        listens=tuple(line for line in read if isinstance(line, ListenLine)),
        playbacks=tuple(line for line in read if isinstance(line, PlaybackLine)),
        suggestions=tuple(line for line in read if isinstance(line, SuggestionLine)),
        facts=tuple(line for line in read if isinstance(line, FactLine)),
    )


def merged(months: Iterable[Lines]) -> Lines:
    every = list(months)
    return Lines(
        began_at=min(
            (month.began_at for month in every if month.began_at is not None),
            default=None,
        ),
        listens=tuple(line for month in every for line in month.listens),
        playbacks=tuple(line for month in every for line in month.playbacks),
        suggestions=tuple(line for month in every for line in month.suggestions),
        facts=tuple(line for month in every for line in month.facts),
    )


_Line = ListenLine | PlaybackLine | SuggestionLine | FactLine


def _line(document: dict[str, Any], started_at: datetime) -> _Line | None:
    """The line ``document`` holds, or None where its kind is unknown or it
    names no release a suggestion or a fact must name."""
    release_id = release_id_of(document)
    ended_at = moment(document.get("ended_at"))
    kind = document.get("kind")
    if kind == listens.KIND:
        return ListenLine(
            started_at,
            ended_at,
            release_id,
            _duration_ms(document),
            document.get("ended_side") is True,
        )
    if kind == playbacks.KIND:
        return PlaybackLine(started_at, ended_at, release_id, _text(document, "side"))
    if release_id is None:
        return None
    if kind == suggestions.KIND:
        return SuggestionLine(started_at, release_id)
    if kind == facts.KIND:
        fact_document = as_object(document.get("fact"))
        return FactLine(
            started_at,
            release_id,
            _text(fact_document, "shape"),
            _text(fact_document, "group"),
        )
    return None


def _duration_ms(line: dict[str, Any]) -> int | None:
    duration_ms = integer(as_object(line.get("track")).get("duration_ms"))
    return duration_ms if duration_ms is not None and duration_ms > 0 else None


def _text(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) and value else None
