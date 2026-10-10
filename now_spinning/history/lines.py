"""The history's lines as written, every one of them, with no judgment on what
they mean."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..files import as_object
from . import facts, listens, playbacks, suggestions
from .files import documents, moment, release_id_of


@dataclass(frozen=True)
class ListenLine:
    started_at: datetime
    ended_at: datetime | None
    release_id: int | None
    duration_ms: int | None
    ended_side: bool


@dataclass(frozen=True)
class PlaybackLine:
    started_at: datetime
    ended_at: datetime | None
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


def read(directory: Path) -> Lines:
    began_at: datetime | None = None
    listen_lines: list[ListenLine] = []
    playback_lines: list[PlaybackLine] = []
    suggestion_lines: list[SuggestionLine] = []
    fact_lines: list[FactLine] = []
    for line in documents(directory):
        started_at = moment(line.get("started_at"))
        if started_at is None:
            continue
        if began_at is None or started_at < began_at:
            began_at = started_at
        release_id = release_id_of(line)
        ended_at = moment(line.get("ended_at"))
        kind = line.get("kind")
        if kind == listens.KIND:
            listen_lines.append(
                ListenLine(
                    started_at,
                    ended_at,
                    release_id,
                    _duration_ms(line),
                    line.get("ended_side") is True,
                )
            )
        elif kind == playbacks.KIND:
            playback_lines.append(
                PlaybackLine(started_at, ended_at, release_id, _text(line, "side"))
            )
        elif release_id is None:
            continue
        elif kind == suggestions.KIND:
            suggestion_lines.append(SuggestionLine(started_at, release_id))
        elif kind == facts.KIND:
            fact_document = as_object(line.get("fact"))
            fact_lines.append(
                FactLine(
                    started_at,
                    release_id,
                    _text(fact_document, "shape"),
                    _text(fact_document, "group"),
                )
            )
    return Lines(
        began_at=began_at,
        listens=tuple(listen_lines),
        playbacks=tuple(playback_lines),
        suggestions=tuple(suggestion_lines),
        facts=tuple(fact_lines),
    )


def _duration_ms(line: dict[str, Any]) -> int | None:
    duration_ms = as_object(line.get("track")).get("duration_ms")
    return duration_ms if isinstance(duration_ms, int) and duration_ms > 0 else None


def _text(document: dict[str, Any], key: str) -> str | None:
    value = document.get(key)
    return value if isinstance(value, str) and value else None
