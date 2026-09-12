"""The session journal: the primary account of a process.

Every process appends JSONL entries on the audio's own time base, and the
terminal log is a rendering of them. Everything logged is journaled.
See docs/journal.md for the format and the entry kinds.

Modules write entries with ``journal.write(entries.SomeThing(...))``. The
journal is a module-level singleton, the way ``logging`` already is throughout
this codebase: nearly every module writes entries, and threading an instance
through every constructor would be all noise. Unconfigured, it degrades to
logging only, which is what tests and ``--durations-report`` get.

A process's entries are split across a succession of files, one per record
played,
and where the boundaries fall is decided from playback: a needle drop, an
identification, a return to idle. Those arrive here as
:func:`playback_began`, :func:`identified` and :func:`playback_ended`, in the
same ambient way an entry does, so nothing has to hold a journal to
place one. How the files are opened, held and named stays inside ``writer.py``
and ``segments.py``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Hashable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .entries import Elapsed, Entry
from .segments import JournalSegmenter, NamedRecord
from .writer import Journal

_journal = Journal()
# The files, and where their boundaries fall. None when the journal is logging
# only, which is the whole of what a journal nobody turned on comes to.
_segments: JournalSegmenter | None = None

__all__ = [
    "Elapsed",
    "NamedRecord",
    "close",
    "configure",
    "elapsed",
    "identified",
    "path",
    "playback_began",
    "playback_ended",
    "set_clock",
    "start",
    "unidentified",
    "write",
    "write_once",
]


def configure(
    *,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Install a journal that renders to the log and writes no files.

    Returns nothing, deliberately: handing the journal back puts ``hold``,
    ``commit`` and ``rotate`` one call away from every caller, and those are
    the file mechanics the segmenter drives. A caller that reaches them is
    placing entries behind its back.
    """
    global _journal, _segments
    _journal.close()
    _journal = Journal(clock=clock)
    _segments = None


def start(
    directory: Path,
    at: datetime,
    *,
    keep: int,
    version: str,
    config: dict[str, Any],
    wav: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Install a journal that writes files, split one per record played."""
    global _segments
    configure(clock=clock)
    _segments = JournalSegmenter(
        _journal,
        directory,
        keep=keep,
        version=version,
        config=config,
        wav=wav,
        wall_clock=wall_clock,
    )
    _segments.start(at)


def close() -> None:
    """Close the file, writing out whatever a hold still has parked."""
    _journal.close()


def set_clock(clock: Callable[[], float]) -> None:
    """Read ``t`` from ``clock`` from here on, in whatever journal is installed.

    For a replay, which drives the analysis on a clock of its own and
    stamps every ``Elapsed`` from it: ``t`` and those fields must be on one
    clock, and the journal is installed before the replay's clock exists.
    """
    _journal.set_clock(clock)


def path() -> Path | None:
    """The file entries are going to, if any."""
    return _journal.path


# -- entries ------------------------------------------------------------------


def write(entry: Entry) -> None:
    _journal.write(entry)


def write_once(key: Hashable, entry: Entry) -> None:
    """Write ``entry`` unless ``key`` has already been written to this file."""
    _journal.write_once(key, entry)


def elapsed(monotonic: float) -> Elapsed:
    """A monotonic moment on the journal's time base."""
    return _journal.elapsed(monotonic)


# -- where the files divide ----------------------------------------------------


def playback_began() -> None:
    """A needle went down: hold the journal until the record playing is known."""
    if _segments is not None:
        _segments.playback_began()


def identified(playing: NamedRecord) -> None:
    """Settle the hold: what was identified decides which file the held entries
    are written to."""
    if _segments is not None:
        _segments.identified(playing)


def unidentified() -> None:
    """Identification gave up: settle the hold rather than wait it out."""
    if _segments is not None:
        _segments.unidentified()


def playback_ended(*, played: bool) -> None:
    """Back to idle. A hold that named nothing settles here."""
    if _segments is not None:
        _segments.playback_ended(played=played)
