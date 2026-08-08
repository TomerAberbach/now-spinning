"""Split the journal into one file per record played.

The service runs for months, so a journal per process is a file that only
grows: at a second of level trace apiece it passes a gigabyte inside a year,
and ``max_sessions`` never gets to bound a directory holding one file. A
journal per *record* is the useful unit anyway — the thing anyone goes
looking for is the session where a particular side misbehaved.

The boundary is idle, but it cannot be drawn there. Playing side B after side
A crosses idle exactly like putting a different record on, and the two are
told apart only by what plays next, which takes an identification to learn.
So a needle drop *holds* the journal (:meth:`Journal.hold`) and the
identification settles where the held entries land: the same file when the
side follows the one before it on the same record, a new one for anything
else — a different record, a side out of order, or nothing identified at all.

A side put on again is told from one resumed by where in it the needle
landed. Coming back to the track the file had reached, or a later one, is a
lift and a re-drop. Landing earlier is the side being played again, which is
the next playthrough and so the next file.

Files are named ``<timestamp>-<artist>-<title>.jsonl``. The timestamp leads so
that lexical order stays chronological for :func:`prune`, and a file whose
record is not yet known carries the timestamp alone until the first
identification renames it.

A :class:`~.writer.Journal` is what the entries go through; the names, the
pruning and the placement are all decided here and it is told.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import entries
from .writer import Journal

_STAMP = "%Y%m%d-%H%M%S"
# The leading timestamp every journal is named with, for its length alone.
_STAMP_EXAMPLE = "20260728-211558"
# Trimmed hard: the timestamp in front is what disambiguates, and a long
# name only makes a directory listing harder to read.
_SLUG_MAX = 48
_UNSLUGGABLE = re.compile(r"[^a-z0-9]+")

# A backstop, not the rule. Identification says when it has given up, and
# that is what normally settles a hold; this catches a session that stopped
# saying anything at all — a wedged loop, a process about to be killed —
# where the only cost of holding on is what a crash would lose.
_PLACEMENT_TIMEOUT_S = 240.0


@dataclass(frozen=True)
class NamedRecord:
    """What a journal is told is playing.

    Not a release: a journal names a file and tells one record's sides apart
    and one playthrough of a side from the next, and needs exactly this much
    to do it. Taking a release instead would have the package everything
    imports depend on the one that fetches from Discogs, for five scalars.
    """

    release_id: int
    artist: str
    title: str
    side: str
    track_index: int


def slug(record: NamedRecord) -> str:
    """A filename fragment for a record, e.g. ``abhi-the-nomad-marbled``.

    A title with nothing ASCII in it slugs to nothing at all, and a journal
    called ``<stamp>-.jsonl`` reads as named while telling a reader less than
    an unnamed one. Such a record is named by its release id instead.
    """
    text = _UNSLUGGABLE.sub("-", f"{record.artist} {record.title}".lower())
    trimmed = text.strip("-")[:_SLUG_MAX].strip("-")
    return trimmed or f"release-{record.release_id}"


def named(path: Path) -> bool:
    """Whether a journal is named for the record it holds."""
    return len(path.stem) > len(_STAMP_EXAMPLE)


def prune(directory: Path, keep: int) -> None:
    """Delete all but the newest ``keep`` journals, unnamed ones first.

    Names lead with a timestamp, so lexical order is chronological. A journal
    named for a record outlives one that never identified anything: a boot
    that fails before the needle goes down leaves the latter, and a restart
    loop producing dozens of them would otherwise push every named journal
    out of the directory in the minutes before anyone noticed.
    """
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
    """How many sides on from ``previous`` ``side`` is, or None if the two
    cannot be compared — a CD-style tracklist has no side letters at all."""
    if previous == side:
        return 0
    if not (len(previous) == 1 and len(side) == 1):
        return None
    if not (previous.isalpha() and side.isalpha()):
        return None
    return ord(side) - ord(previous)


@dataclass(frozen=True)
class _Continue:
    """The held entries belong in the file already open."""

    reason: str


@dataclass(frozen=True)
class _Split:
    """They belong in a new one."""

    reason: str


# Where a needle drop's entries land, and what to record as the cause.
_Placement = _Continue | _Split


class JournalSegmenter:
    """Which journal file each entry belongs in."""

    def __init__(
        self,
        journal: Journal,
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
        # The record the open file holds, and the last side of it played.
        self._release_id: int | None = None
        self._side: str | None = None
        # How far into the side this file has got, so a re-drop is told from
        # the side being played again.
        self._track_index: int | None = None
        self._named = False
        # A side played into the open file without ever being identified, so
        # the file is spoken for even though no release claims it.
        self._holds_unnamed = False
        # When the current hold began, or None when writing straight through.
        self._held_since: float | None = None
        # The file the entries are going to. Every one of them is named here.
        self._current: Path | None = None

    def start(self, at: datetime) -> None:
        """Open the process's first journal."""
        prune(self._directory, self._keep - 1)
        self._current = self._path(at)
        self._journal.rotate(self._current, first=self._header(at))

    # -- boundaries -----------------------------------------------------------

    def playback_began(self, now: float) -> None:
        """A needle went down: hold until the record playing is known."""
        if self._held_since is not None:
            return
        self._held_since = now
        self._journal.hold()
        self._journal.write(entries.JournalHeld())

    def identified(self, playing: NamedRecord) -> None:
        """Settle a hold now that what is playing has been named."""
        if self._held_since is not None:
            self._held_since = None
            match self._verdict(playing):
                case _Split(reason=reason):
                    self._split(playing, reason=reason)
                case _Continue(reason=reason):
                    # After the held entries: the decision follows its evidence.
                    self._journal.commit()
                    self._journal.write(
                        entries.JournalContinued(
                            reason=reason, side=playing.side or None
                        )
                    )
        self._release_id = playing.release_id
        self._side = playing.side
        self._track_index = playing.track_index
        self._holds_unnamed = False
        if not self._named:
            self._name_for(playing)

    def unidentified(self) -> None:
        """Nothing is going to name what is playing: settle the hold now.

        A record that cannot be named is not the one already in the open
        file, so it gets one of its own.
        """
        if self._held_since is None:
            return
        self._held_since = None
        self._split(reason="unidentified")

    def playback_ended(self, *, played: bool) -> None:
        """Back to idle. A hold that named nothing settles here.

        A needle drop that never became music took nothing off the shelf, so
        it stays with the file it interrupted; anything that actually played
        without ever being identified gets its own, since a record that
        cannot be named is not the one already in the file.
        """
        if self._held_since is None:
            return
        self._held_since = None
        if played:
            self._split(reason="unidentified")
        else:
            self._journal.commit()
            self._journal.write(entries.JournalContinued(reason="false_start"))

    def poll(self, now: float) -> None:
        """Settle a hold that has outlasted any identification still coming."""
        if self._held_since is None:
            return
        if now - self._held_since < _PLACEMENT_TIMEOUT_S:
            return
        self._held_since = None
        self._split(reason="unidentified")

    # -- internals ------------------------------------------------------------

    def _verdict(self, playing: NamedRecord) -> _Placement:
        """Where a needle drop's held entries belong, and why."""
        if self._release_id is None:
            # Nothing has been identified into this file yet, so it is this
            # record's file — unless a side nobody could name already has it.
            if self._holds_unnamed:
                return _Split("different_record")
            return _Continue("first_record")
        if self._release_id != playing.release_id:
            return _Split("different_record")
        step = _side_step(self._side or "", playing.side)
        if step == 0:
            if (
                self._track_index is not None
                and playing.track_index < self._track_index
            ):
                # Behind where this file's side had got to: the side is being
                # played again, and a playthrough is what a file holds.
                return _Split("restarted")
            # The needle came back to the side it left, at or past where it
            # left off: a lift long enough to settle to idle, not a new record.
            return _Continue("same_side")
        if step == 1:
            return _Continue("next_side")
        # Some other side of the record this file already holds: side A after
        # side B, or a jump over a side. The record is the same one, so saying
        # it changed would send a reader of the journal looking for a record
        # that never went on.
        return _Split("out_of_order")

    def _split(self, playing: NamedRecord | None = None, *, reason: str) -> None:
        prune(self._directory, self._keep - 1)
        at = self._wall_clock()
        path = self._path(at, playing)
        previous, self._current = self._current, path
        self._journal.rotate(
            path,
            last=entries.JournalSplit(path=path.name, reason=reason),
            first=self._header(at, previous=previous.name if previous else None),
        )
        self._release_id = None
        self._side = None
        self._track_index = None
        self._named = playing is not None
        self._holds_unnamed = playing is None

    def _name_for(self, playing: NamedRecord) -> None:
        path = self._current
        if path is None:
            return
        self._current = path.with_name(f"{path.stem}-{slug(playing)}{path.suffix}")
        self._journal.rename(self._current)
        self._named = True
        self._journal.write(entries.JournalNamed(path=self._current.name))

    def _path(self, at: datetime, playing: NamedRecord | None = None) -> Path:
        stem = at.strftime(_STAMP)
        if playing is not None:
            stem = f"{stem}-{slug(playing)}"
        return self._directory / f"{stem}.jsonl"

    def _header(self, at: datetime, *, previous: str | None = None) -> entries.Entry:
        return entries.SessionStarted(
            version=self._version,
            started_at=at.isoformat(),
            config=self._config,
            wav=self._wav,
            previous=previous,
        )
