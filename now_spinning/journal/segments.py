from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..clock import utc_now
from . import entries
from .writer import JournalFile


@dataclass(frozen=True)
class NamedRelease:
    """Not a Release: the journal package imports nothing of ours."""

    release_id: int
    artist: str
    title: str
    side: str
    track_index: int


@dataclass(frozen=True)
class _Continue:
    reason: str


@dataclass(frozen=True)
class _Split:
    reason: str


_Placement = _Continue | _Split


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
        wall_clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        """``monotonic`` times how long a file has been open, in real seconds
        whatever time base the journal stamps entries on."""
        self._journal = journal
        self._directory = directory
        self._keep = keep
        self._version = version
        self._config = config
        self._wav = wav
        self._wall_clock = wall_clock
        self._monotonic = monotonic
        self._holding: _Holding = _Empty()
        self._held: _Held | None = None
        self._current: Path | None = None
        self._opened_at = monotonic()
        self._played_until: float | None = None

    def start(self, at: datetime) -> None:
        self._make_room()
        self._current = self._path(at)
        self._journal.rotate(self._current, first_entry=self._header(at))
        self._opened_at = self._monotonic()

    def playback_began(self) -> None:
        if self._held is not None:
            return
        played_until = self._played_until
        self._held = _Held(
            idle_before_s=None
            if played_until is None
            else self._journal.now() - played_until
        )
        self._journal.hold()
        self._journal.write(entries.JournalHeld())

    def identified(self, named_release: NamedRelease) -> None:
        if (held := self._held) is not None:
            self._held = None
            match self._verdict(held, named_release):
                case _Split(reason=reason):
                    self._split(named_release, reason=reason)
                case _Continue(reason=reason):
                    self._journal.commit()
                    self._journal.write(
                        entries.JournalContinued(
                            reason=reason, side=named_release.side or None
                        )
                    )
        self._holding = _Identified(
            named_release.release_id, named_release.side, named_release.track_index
        )
        if self._current is not None and not named(self._current):
            self._name_for(named_release)

    def _verdict(self, held: _Held, named_release: NamedRelease) -> _Placement:
        match self._holding:
            case _Empty():
                return _Continue("first_record")
            case _Unnamed():
                return _Split("different_record")
            case _Identified() as identified:
                placement = _placed_against(identified, named_release)
                if (
                    placement == _Continue("same_side")
                    and held.idle_before_s is not None
                    and held.idle_before_s > _SAME_PLAY_S
                ):
                    return _Split("restarted")
                return placement

    def _name_for(self, named_release: NamedRelease) -> None:
        """Stamps the name afresh, from now less the real seconds since the
        file opened: a Pi boots on the clock it last saved, and the stamp taken at
        boot can be days stale by the time the network sets the clock."""
        if self._current is None:
            return
        stamp = self._wall_clock() - timedelta(
            seconds=self._monotonic() - self._opened_at
        )
        self._current = self._path(stamp, named_release)
        self._journal.rename(self._current)
        self._journal.write(entries.JournalNamed(path=self._current.name))

    def unidentified(self) -> None:
        if self._held is None:
            return
        self._held = None
        self._split(reason="unidentified")

    def playback_ended(self, *, played: bool) -> None:
        if played:
            # On the time base, so a replay idles as long as the session did.
            self._played_until = self._journal.now()
        if self._held is None:
            return
        self._held = None
        if played:
            self._split(reason="unidentified")
        else:
            self._journal.commit()
            self._journal.write(entries.JournalContinued(reason="false_start"))

    def _split(self, named_release: NamedRelease | None = None, *, reason: str) -> None:
        self._make_room()
        at = self._wall_clock()
        path = self._path(at, named_release)
        previous_path, self._current = self._current, path
        self._journal.rotate(
            path,
            last_entry=entries.JournalSplit(path=path.name, reason=reason),
            first_entry=self._header(
                at, previous=previous_path.name if previous_path else None
            ),
        )
        self._opened_at = self._monotonic()
        self._holding = _Unnamed() if named_release is None else _Empty()

    def _make_room(self) -> None:
        # One of the kept slots is for the file about to open.
        prune(self._directory, self._keep - 1, open_path=self._current)

    def _path(self, at: datetime, named_release: NamedRelease | None = None) -> Path:
        stem = at.strftime(_STAMP)
        if named_release is not None:
            stem = f"{stem}-{_release_slug(named_release)}"
        return self._directory / f"{stem}.jsonl"

    def _header(self, at: datetime, *, previous: str | None = None) -> entries.Entry:
        return entries.ProcessStarted(
            version=self._version,
            started_at=at.isoformat(),
            config=self._config,
            wav=self._wav,
            previous=previous,
        )


_SAME_PLAY_S = 3600.0
"""History's ``SAME_PLAY``: a side going back on after this long idle begins another
of the record's release plays, and goes to a file of its own."""


@dataclass(frozen=True)
class _Held:
    """A playback whose file is unsettled. ``idle_before_s`` is how long the
    turntable stood idle before it, on the time base, and None for the first."""

    idle_before_s: float | None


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


def _placed_against(identified: _Identified, named_release: NamedRelease) -> _Placement:
    if identified.release_id != named_release.release_id:
        return _Split("different_record")
    step = _side_step(identified.side, named_release.side)
    if step == 0:
        if named_release.track_index < identified.track_index:
            return _Split("restarted")
        return _Continue("same_side")
    if step == 1:
        return _Continue("next_side")
    return _Split("out_of_order")


def _side_step(previous: str, side: str) -> int | None:
    if previous == side:
        return 0
    if not (len(previous) == 1 and len(side) == 1):
        return None
    if not (previous.isalpha() and side.isalpha()):
        return None
    return ord(side) - ord(previous)


def _release_slug(named_release: NamedRelease) -> str:
    return slug_or_id(
        f"{named_release.artist} {named_release.title}", named_release.release_id
    )


def slug_or_id(text: str, release_id: int) -> str:
    return slug(text) or f"release-{release_id}"


def slug(text: str) -> str:
    lowered = _UNSLUGGABLE.sub("-", text.lower())
    return lowered.strip("-")[:_SLUG_MAX].strip("-")


_UNSLUGGABLE = re.compile(r"[^a-z0-9]+")
_SLUG_MAX = 48


def prune(directory: Path, keep: int, *, open_path: Path | None = None) -> None:
    """Delete the oldest journals past ``keep``, unnamed ones first. The open
    file counts toward ``keep`` but is never deleted: an unlinked file still
    takes the entries written to it, and the next header would name a file
    that is gone."""
    if not directory.is_dir():
        return
    journal_paths = sorted(
        path for path in directory.glob("*.jsonl") if path != open_path
    )
    if open_path is not None and open_path.exists():
        keep -= 1
    excess = len(journal_paths) - keep
    if excess <= 0:
        return
    for stale_path in sorted(journal_paths, key=lambda path: (named(path), path.name))[
        :excess
    ]:
        try:
            stale_path.unlink()
        except OSError:
            pass


def named(path: Path) -> bool:
    return len(path.stem) > len(_STAMP_EXAMPLE)


_STAMP_EXAMPLE = "20260728-211558"
"""Must be as long as what _STAMP formats to."""

_STAMP = "%Y%m%d-%H%M%S"
