"""Split the journal into one file per record played.

The service runs for months, so a journal per process is a file that only
grows: at a second of level trace apiece it passes a gigabyte inside a year,
and ``keep_sessions`` never gets to bound a directory holding one file. A
journal per *record* is the useful unit anyway — the thing anyone goes
looking for is the session where a particular side misbehaved.

The boundary is idle, but it cannot be drawn there. Playing side B after side
A crosses idle exactly like putting a different record on, and the two are
told apart only by what plays next, which takes an identification to learn.
So a needle drop *holds* the journal (:meth:`Journal.hold`) and the
identification settles where the held records land: the same file when the
side follows the one before it on the same record, a new one for anything
else — a different record, a side out of order, or nothing identified at all.

Files are named ``<timestamp>-<artist>-<title>.jsonl``. The timestamp leads so
that lexical order stays chronological for :func:`~.writer.prune`, and a file
whose record is not yet known carries the timestamp alone until the first
identification renames it.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..catalog.release import Release, Track
from . import records
from .writer import commit, configure, current, hold, prune, rename, rotate, write

_STAMP = "%Y%m%d-%H%M%S"
# Trimmed hard: the timestamp in front is what disambiguates, and a long
# name only makes a directory listing harder to read.
_SLUG_MAX = 48
_UNSLUGGABLE = re.compile(r"[^a-z0-9]+")

# How long a needle drop holds the journal before it is called a new record.
# Comfortably past the whole identify budget, so the normal answer arrives
# first; what has not been named by then is not going to be, and holding
# longer only widens what a crash would lose.
_PLACEMENT_TIMEOUT_S = 240.0


def slug(release: Release) -> str:
    """A filename fragment for a release, e.g. ``abhi-the-nomad-marbled``."""
    text = _UNSLUGGABLE.sub("-", f"{release.artist} {release.title}".lower())
    return text.strip("-")[:_SLUG_MAX].strip("-")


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


class JournalSegmenter:
    """Which journal file each record belongs in."""

    def __init__(
        self,
        directory: Path,
        *,
        keep: int,
        version: str,
        config: dict[str, Any],
        wav: str | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self._directory = directory
        self._keep = keep
        self._version = version
        self._config = config
        self._wav = wav
        self._clock = clock
        self._wall_clock = wall_clock
        # The record the open file holds, and the last side of it played.
        self._release_id: int | None = None
        self._side: str | None = None
        self._named = False
        # A side played into the open file without ever being identified, so
        # the file is spoken for even though no release claims it.
        self._holds_unnamed = False
        # When the current hold began, or None when writing straight through.
        self._held_since: float | None = None

    def start(self, at: datetime) -> None:
        """Open the run's first journal."""
        prune(self._directory, self._keep - 1)
        configure(self._path(at))
        write(self._header(at))

    # -- boundaries -----------------------------------------------------------

    def playback_began(self, now: float) -> None:
        """A needle went down: hold until the record playing is known."""
        if self._held_since is not None:
            return
        self._held_since = now
        hold()
        write(records.JournalHeld())

    def identified(self, release: Release, track: Track) -> bool:
        """Settle a hold now that ACR has named what is playing.

        Returns whether a new file was started, which is to say whether
        anything already journaled about this release is still in reach.
        """
        split = False
        if self._held_since is not None:
            self._held_since = None
            reason = self._verdict(release, track.side)
            if reason is None:
                self._split(release, reason="different_record")
                split = True
            else:
                # After the held records: the decision follows its evidence.
                commit()
                write(records.JournalContinued(reason=reason, side=track.side or None))
        self._release_id = release.discogs_id
        self._side = track.side
        self._holds_unnamed = False
        if not self._named:
            self._name_for(release)
        return split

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
            commit()
            write(records.JournalContinued(reason="false_start"))

    def poll(self, now: float) -> None:
        """Settle a hold that has outlasted the identify budget."""
        if self._held_since is None:
            return
        if now - self._held_since < _PLACEMENT_TIMEOUT_S:
            return
        self._held_since = None
        self._split(reason="unidentified")

    # -- internals ------------------------------------------------------------

    def _verdict(self, release: Release, side: str) -> str | None:
        """Why the held records belong in the open file, or None if they don't."""
        if self._release_id is None:
            # Nothing has been identified into this file yet, so it is this
            # record's file — unless a side nobody could name already has it.
            return None if self._holds_unnamed else "first_record"
        if self._release_id != release.discogs_id:
            return None
        step = _side_step(self._side or "", side)
        if step == 0:
            # The needle came back to the side it left: a lift long enough to
            # settle to idle, not a new record.
            return "same_side"
        return "next_side" if step == 1 else None

    def _split(self, release: Release | None = None, *, reason: str) -> None:
        prune(self._directory, self._keep - 1)
        at = self._wall_clock()
        path = self._path(at, release)
        previous = current().path
        rotate(
            path,
            last=records.JournalSplit(path=path.name, reason=reason),
            first=self._header(at, previous=previous.name if previous else None),
        )
        self._release_id = None
        self._side = None
        self._named = release is not None
        self._holds_unnamed = release is None

    def _name_for(self, release: Release) -> None:
        path = current().path
        if path is None:
            return
        named = path.with_name(f"{path.stem}-{slug(release)}{path.suffix}")
        rename(named)
        self._named = True
        write(records.JournalNamed(path=named.name))

    def _path(self, at: datetime, release: Release | None = None) -> Path:
        stem = at.strftime(_STAMP)
        if release is not None:
            stem = f"{stem}-{slug(release)}"
        return self._directory / f"{stem}.jsonl"

    def _header(self, at: datetime, *, previous: str | None = None) -> records.Record:
        return records.SessionStarted(
            version=self._version,
            started_at=at.isoformat(),
            config=self._config,
            wav=self._wav,
            previous=previous,
        )
