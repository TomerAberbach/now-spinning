"""The session journal: the primary record of a run.

Every run appends JSONL records on the audio's own time base, and the terminal
log is a rendering of them — nothing is logged that isn't journaled. See
docs/journal.md for the format and the record kinds.

Modules write records with ``journal.write(records.SomeThing(...))``. The
journal is a module-level singleton, the way ``logging`` already is throughout
this codebase: nearly every module writes records, and threading an instance
through every constructor would be all noise. Unconfigured, it degrades to
logging only, which is what tests and ``--durations-report`` get.

A run's records are split across a succession of files, one per record played,
and where the boundaries fall is decided from playback: a needle drop, an
identification, a return to idle. Those arrive here as
:func:`playback_began`, :func:`identified` and :func:`playback_ended`, in the
same ambient way a record does, so nothing has to carry a journal around to
place one. How the files are opened, held and named stays inside ``writer.py``
and ``segments.py``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Hashable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .records import Record
from .segments import JournalSegmenter, NamedRecord
from .writer import Journal

_journal = Journal()
# The files, and where their boundaries fall. None when the journal is logging
# only, which is the whole of what a journal nobody turned on comes to.
_segments: JournalSegmenter | None = None

__all__ = [
    "Journal",
    "close",
    "configure",
    "elapsed",
    "identified",
    "path",
    "playback_began",
    "playback_ended",
    "poll",
    "start",
    "unidentified",
    "write",
    "write_once",
]


def configure(
    *,
    clock: Callable[[], float] = time.monotonic,
    logger: logging.Logger | None = None,
) -> None:
    """Install a journal that renders to the log and writes no files.

    Returns nothing, deliberately: handing the journal back puts ``hold``,
    ``commit`` and ``rotate`` one call away from every caller, and those are
    the file mechanics the segmenter drives. A caller that reaches them is
    placing records behind its back.
    """
    global _journal, _segments
    _journal.close()
    _journal = Journal(clock=clock, logger=logger)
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
    _journal.close()


def path() -> Path | None:
    """The file records are going to, if any."""
    return _journal.path


# -- records ------------------------------------------------------------------


def write(record: Record) -> None:
    _journal.write(record)


def write_once(key: Hashable, record: Record) -> None:
    """Write ``record`` unless ``key`` has already been written to this file."""
    _journal.write_once(key, record)


def elapsed(monotonic: float) -> float:
    return _journal.elapsed(monotonic)


# -- where the files divide ----------------------------------------------------


def playback_began(now: float) -> None:
    """A needle went down: hold the journal until the record playing is known."""
    if _segments is not None:
        _segments.playback_began(now)


def identified(playing: NamedRecord) -> None:
    """Settle the hold: what was identified decides which file the held records
    land in."""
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


def poll(now: float) -> None:
    """Settle a hold that has outlasted the identify budget."""
    if _segments is not None:
        _segments.poll(now)
