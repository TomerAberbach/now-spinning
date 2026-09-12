from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import entries
from .writer import JournalFile

_STAMP = "%Y%m%d-%H%M%S"
# Must be as long as what _STAMP formats to.
_STAMP_EXAMPLE = "20260728-211558"
_SLUG_MAX = 48
_UNSLUGGABLE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class NamedRelease:
    """Not a Release: the journal package imports nothing of ours."""

    release_id: int
    artist: str
    title: str
    side: str
    track_index: int


def slug(text: str) -> str:
    lowered = _UNSLUGGABLE.sub("-", text.lower())
    return lowered.strip("-")[:_SLUG_MAX].strip("-")


def slug_or_id(text: str, release_id: int) -> str:
    return slug(text) or f"release-{release_id}"


def _record_slug(record: NamedRelease) -> str:
    return slug_or_id(f"{record.artist} {record.title}", record.release_id)


def named(path: Path) -> bool:
    return len(path.stem) > len(_STAMP_EXAMPLE)


def prune(directory: Path, keep: int) -> None:
    if not directory.is_dir():
        return
    journals = sorted(directory.glob("*.jsonl"))
    excess = len(journals) - keep
    if excess <= 0:
        return
    for stale in sorted(journals, key=lambda path: (named(path), path.name))[:excess]:
        try:
            stale.unlink()
        except OSError:
            pass


def _side_step(previous: str, side: str) -> int | None:
    if previous == side:
        return 0
    if not (len(previous) == 1 and len(side) == 1):
        return None
    if not (previous.isalpha() and side.isalpha()):
        return None
    return ord(side) - ord(previous)


@dataclass(frozen=True)
class _Continue:
    reason: str


@dataclass(frozen=True)
class _Split:
    reason: str


_Placement = _Continue | _Split


@dataclass(frozen=True)
class _Empty: ...


@dataclass(frozen=True)
class _Unnamed: ...


@dataclass(frozen=True)
class _Identified:
    release_id: int
    side: str
    track_index: int


_Holding = _Empty | _Unnamed | _Identified


def _placed_against(held: _Identified, playing: NamedRelease) -> _Placement:
    if held.release_id != playing.release_id:
        return _Split("different_record")
    step = _side_step(held.side, playing.side)
    if step == 0:
        if playing.track_index < held.track_index:
            return _Split("restarted")
        return _Continue("same_side")
    if step == 1:
        return _Continue("next_side")
    return _Split("out_of_order")


class JournalSegmenter:
    def __init__(
        self,
        journal: JournalFile,
        directory: Path,
        *,
        keep: int,
        version: str,
        config: dict[str, Any],
        wav: str | None = None,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._journal = journal
        self._directory = directory
        self._keep = keep
        self._version = version
        self._config = config
        self._wav = wav
        self._wall_clock = wall_clock
        self._holds: _Holding = _Empty()
        self._holding = False
        self._current: Path | None = None

    def start(self, at: datetime) -> None:
        prune(self._directory, self._keep - 1)
        self._current = self._path(at)
        self._journal.rotate(self._current, first=self._header(at))

    def playback_began(self) -> None:
        if self._holding:
            return
        self._holding = True
        self._journal.hold()
        self._journal.write(entries.JournalHeld())

    def identified(self, playing: NamedRelease) -> None:
        if self._holding:
            self._holding = False
            match self._verdict(playing):
                case _Split(reason=reason):
                    self._split(playing, reason=reason)
                case _Continue(reason=reason):
                    self._journal.commit()
                    self._journal.write(
                        entries.JournalContinued(
                            reason=reason, side=playing.side or None
                        )
                    )
        self._holds = _Identified(playing.release_id, playing.side, playing.track_index)
        if self._current is not None and not named(self._current):
            self._name_for(playing)

    def unidentified(self) -> None:
        if not self._holding:
            return
        self._holding = False
        self._split(reason="unidentified")

    def playback_ended(self, *, played: bool) -> None:
        if not self._holding:
            return
        self._holding = False
        if played:
            self._split(reason="unidentified")
        else:
            self._journal.commit()
            self._journal.write(entries.JournalContinued(reason="false_start"))

    def _verdict(self, playing: NamedRelease) -> _Placement:
        match self._holds:
            case _Empty():
                return _Continue("first_record")
            case _Unnamed():
                return _Split("different_record")
            case _Identified() as held:
                return _placed_against(held, playing)

    def _split(self, playing: NamedRelease | None = None, *, reason: str) -> None:
        prune(self._directory, self._keep - 1)
        at = self._wall_clock()
        path = self._path(at, playing)
        previous, self._current = self._current, path
        self._journal.rotate(
            path,
            last=entries.JournalSplit(path=path.name, reason=reason),
            first=self._header(at, previous=previous.name if previous else None),
        )
        self._holds = _Unnamed() if playing is None else _Empty()

    def _name_for(self, playing: NamedRelease) -> None:
        path = self._current
        if path is None:
            return
        self._current = path.with_name(
            f"{path.stem}-{_record_slug(playing)}{path.suffix}"
        )
        self._journal.rename(self._current)
        self._journal.write(entries.JournalNamed(path=self._current.name))

    def _path(self, at: datetime, playing: NamedRelease | None = None) -> Path:
        stem = at.strftime(_STAMP)
        if playing is not None:
            stem = f"{stem}-{_record_slug(playing)}"
        return self._directory / f"{stem}.jsonl"

    def _header(self, at: datetime, *, previous: str | None = None) -> entries.Entry:
        return entries.ProcessStarted(
            version=self._version,
            started_at=at.isoformat(),
            config=self._config,
            wav=self._wav,
            previous=previous,
        )
