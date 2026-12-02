from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from ..clock import utc_now
from ..playback import SAME_PLAY, release_name
from . import entries
from .entries import Elapsed
from .writer import JournalFile


@dataclass(frozen=True)
class NamedRelease:
    """Not a Release: the journal package imports nothing of ours."""

    release_id: int
    artist: str | None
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
        at: datetime,
        *,
        keep: int,
        version: str,
        config: dict[str, Any],
        wall_clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        """Opens the first file, stamped ``at``. ``monotonic`` times how long a
        file has been open, in real seconds whatever time base the journal
        stamps entries on."""
        self._journal = journal
        self._directory = directory
        self._keep = keep
        self._version = version
        self._config = config
        self._wall_clock = wall_clock
        self._monotonic = monotonic
        self._contents: _Contents = _NothingYet()
        self._held: _Held | None = None
        self._played_until: float | None = None
        self._recordings: list[Recording] = []
        self._prune_for_new_file(open_path=None)
        self._journal.rotate(self._free_path(at), first_entry=self._header(at))
        self._last_opened = self._journal.path
        self._opened_at = monotonic()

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
            self._settle(held, named_release)
        self._contents = _Identified(
            named_release.release_id, named_release.side, named_release.track_index
        )
        if (path := self._journal.path) is not None and not named(path):
            self._name_for(named_release)

    def _settle(self, held: _Held, named_release: NamedRelease) -> None:
        match self._placement(held, named_release):
            case _Split(reason=reason):
                self._split(named_release, reason=reason)
            case _Continue() if self._journal.path is None:
                self._split(named_release, reason="reopened")
            case _Continue(reason=reason):
                self._journal.commit()
                self._journal.write(
                    entries.JournalContinued(
                        reason=reason, side=named_release.side or None
                    )
                )

    def _placement(self, held: _Held, named_release: NamedRelease) -> _Placement:
        match self._contents:
            case _NothingYet():
                return _Continue("first_record")
            case _Unidentified():
                return _Split("different_record")
            case _Identified() as identified:
                placement = _placed_against(identified, named_release)
                if isinstance(placement, _Continue) and not _same_play(held):
                    return _Split("another_play")
                return placement

    def _name_for(self, named_release: NamedRelease) -> None:
        path = self._free_path(self._opened_stamp(), named_release)
        try:
            self._journal.rename(path)
        except OSError:
            return
        self._last_opened = path
        self._journal.write(entries.JournalNamed(path=path.name))
        self._rename_recordings(path)

    def _opened_stamp(self) -> datetime:
        """When the open file opened, as now less the real seconds since: a Pi
        boots on the clock it last saved, and the stamp taken at boot can be days
        stale by the time the network sets the clock."""
        return self._wall_clock() - timedelta(
            seconds=self._monotonic() - self._opened_at
        )

    def unidentified(self) -> None:
        held = self._held
        if held is None or self._may_continue(held):
            return
        self._held = None
        self._split(reason="unidentified")

    def _may_continue(self, held: _Held) -> bool:
        """A later identification can still show the playback is the next side of
        the record the open file holds."""
        return isinstance(self._contents, _Identified) and _same_play(held)

    def playback_ended(self, *, played: bool) -> None:
        if played:
            # On the time base, so a replay idles as long as the live process did.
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
        self._prune_for_new_file(open_path=self._journal.path)
        at = self._wall_clock()
        path = self._free_path(at, named_release)
        previous = None if self._last_opened is None else self._last_opened.name
        self._journal.rotate(
            path,
            last_entry=entries.JournalSplit(path=path.name, reason=reason),
            first_entry=self._header(at, previous=previous),
        )
        self._opened_at = self._monotonic()
        self._contents = _Unidentified()
        if (opened := self._journal.path) is not None:
            self._last_opened = opened
            self._move_open_recordings(opened)

    def open_recording(self) -> Recording | None:
        if (journal_path := self._journal.path) is None:
            return None
        path = _free_recording_path(journal_path)
        recording = Recording(path, path.open("xb"), self._journal)
        self._recordings.append(recording)
        return recording

    def _move_open_recordings(self, journal_path: Path) -> None:
        """A recording still being written follows the process into the new
        file, which records where its first block fell. One already closed stays
        with the file it was made in."""
        self._recordings = [
            recording for recording in self._recordings if not recording.closed
        ]
        self._rename_recordings(journal_path)
        for recording in self._recordings:
            # A first block not yet written is journaled in the new file itself.
            if (first_block_t := recording.first_block_t) is not None:
                self._journal.write(
                    entries.WavContinued(
                        path=str(recording.path), first_block_t=first_block_t
                    )
                )

    def _rename_recordings(self, journal_path: Path) -> None:
        for recording in self._recordings:
            try:
                recording.rename(_free_recording_path(journal_path, recording))
            except OSError:
                pass

    def _prune_for_new_file(self, *, open_path: Path | None) -> None:
        # One of the kept slots is for the file about to open.
        prune(self._directory, self._keep - 1, open_path=open_path)

    def _free_path(
        self, at: datetime, named_release: NamedRelease | None = None
    ) -> Path:
        """Stamped ``at``, or a second later for each file that has the stamp. A Pi
        that loses power twice before saving its clock boots both times on the same
        stamp, and opening an existing file appends to it."""
        # Path.exists raises for a directory that cannot be read.
        while os.path.exists(path := self._path(at, named_release)):
            at += timedelta(seconds=1)
        return path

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
            previous=previous,
        )


def _free_recording_path(
    journal_path: Path, recording: Recording | None = None
) -> Path:
    """``<journal stem>.wav``, or ``<journal stem>.<n>.wav`` once that is
    taken. ``recording`` may keep the path it already has."""
    number = 1
    while True:
        suffix = ".wav" if number == 1 else f".{number}.wav"
        path = journal_path.with_name(f"{journal_path.stem}{suffix}")
        if (recording is not None and path == recording.path) or not path.exists():
            return path
        number += 1


class Recording:
    """An audio file named after a journal file and renamed along with it.
    Until it is closed, a split moves it into the new journal file. Whoever
    writes the file closes it."""

    def __init__(self, path: Path, file: BinaryIO, journal: JournalFile):
        self.file = file
        self.first_block_t: Elapsed | None = None
        self._path = path
        self._journal = journal

    @property
    def path(self) -> Path:
        return self._path

    @property
    def closed(self) -> bool:
        return self.file.closed

    def close(self) -> None:
        self.file.close()

    def first_block(self) -> None:
        """Writes ``wav.first_block``, and keeps its ``t`` for any file a split
        moves the recording into. The ``t`` is kept first, so a split that reads
        none finds the entry in its own file."""
        self.first_block_t = Elapsed(round(self._journal.now(), 3))
        self._journal.write(entries.WavFirstBlock(path=str(self._path)))

    def rename(self, path: Path) -> None:
        if path != self._path:
            self._path.rename(path)
            self._path = path


@dataclass(frozen=True)
class _Held:
    """A playback whose file is unsettled."""

    idle_before_s: float | None
    """How long the turntable stood idle before it, on the time base, and None for the
    first."""


def _same_play(held: _Held) -> bool:
    return held.idle_before_s is None or held.idle_before_s <= SAME_PLAY.total_seconds()


@dataclass(frozen=True)
class _NothingYet: ...


@dataclass(frozen=True)
class _Unidentified: ...


@dataclass(frozen=True)
class _Identified:
    release_id: int
    side: str
    track_index: int


_Contents = _NothingYet | _Unidentified | _Identified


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
        release_name(named_release.artist, named_release.title),
        named_release.release_id,
    )


def slug_or_id(text: str, release_id: int) -> str:
    return slug(text) or f"release-{release_id}"


def slug(text: str) -> str:
    lowered = _UNSLUGGABLE.sub("-", text.lower())
    return lowered.strip("-")[:_SLUG_MAX].strip("-")


_UNSLUGGABLE = re.compile(r"[^a-z0-9]+")
_SLUG_MAX = 48


def prune(directory: Path, keep: int, *, open_path: Path | None = None) -> None:
    """Delete the oldest journals past ``keep``, unnamed ones first but for the
    newest few, and the recordings named after them. The open
    file counts toward ``keep`` but is never deleted: an unlinked file still
    takes the entries written to it, and the next header would name a file that
    is gone."""
    try:
        paths = list(directory.iterdir())
    except OSError:
        return
    journal_paths = sorted(
        path for path in paths if path.suffix == ".jsonl" and path != open_path
    )
    if open_path in paths:
        keep -= 1
    excess = len(journal_paths) - keep
    if excess <= 0:
        return
    recordings = _recordings_by_stem(paths)
    # A process that failed while idle leaves an unnamed journal, and the next
    # process prunes as it starts.
    recent = set(journal_paths[-_NEWEST_SPARED:])
    for stale_path in sorted(
        journal_paths,
        key=lambda path: (path in recent, named(path), path.name),
    )[:excess]:
        for path in (stale_path, *recordings.get(stale_path.stem, [])):
            try:
                path.unlink()
            except OSError:
                pass


_NEWEST_SPARED = 3
"""More would cost a restart loop that fails while idle as many named journals."""


def _recordings_by_stem(paths: list[Path]) -> dict[str, list[Path]]:
    """``<stem>.wav`` and ``<stem>.<n>.wav`` under their journal's stem, which
    holds no dot."""
    by_stem: dict[str, list[Path]] = {}
    for path in paths:
        if path.suffix == ".wav":
            by_stem.setdefault(path.name.split(".", 1)[0], []).append(path)
    return by_stem


def named(path: Path) -> bool:
    return len(path.stem) > _STAMP_LENGTH


_STAMP = "%Y%m%d-%H%M%S"
_STAMP_LENGTH = len(datetime(2000, 1, 1).strftime(_STAMP))
