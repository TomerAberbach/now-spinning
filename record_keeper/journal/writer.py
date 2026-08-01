"""Write journal records to JSONL and render them to the terminal log.

One object owns both halves so they cannot drift: ``write`` serializes the
record's fields to the file and hands its ``message()`` to the logger.

The file is never filtered by log level. ``-v`` decides what reaches the
terminal; a production session still journals every debug-level decision,
which is the whole reason the journal exists.

A run writes a succession of files rather than one (see ``segments.py``), so
``rotate`` moves to the next while ``hold``/``commit`` park the records
written before it is known which file they belong to. ``t`` is unaffected:
one epoch spans the run, so a later file's records simply start further from
zero, and every ``*_t`` field a record carries stays comparable with them.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, cast

from .records import Record

log = logging.getLogger("record_keeper")


def _encode(value: object) -> object:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set | frozenset | tuple):
        return list(cast("Iterable[Any]", value))
    return str(value)


def entry(record: Record, *, seq: int, t: float) -> dict[str, Any]:
    """One record as it appears on a journal line, reserved keys first.

    Fields that are ``None`` are left out rather than written as nulls: they
    mean "not applicable" everywhere in the schema, a reader reaches them
    through ``.get`` either way, and on the level trace — most of a journal's
    bulk — the two always-null telemetry fields are a fifth of each record.
    """
    fields = {key: value for key, value in asdict(record).items() if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": record.kind, **fields}


def dumps(line: dict[str, Any]) -> str:
    return json.dumps(line, default=_encode)


class Journal:
    """A run's record files, plus their rendering to the log.

    Constructed without a path it logs only, which is what tests and the
    reporting subcommands get.
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        logger: logging.Logger | None = None,
    ):
        self._path = path
        self._clock = clock
        self._epoch = clock()
        self._log = logger or log
        # Writes come from the analysis loop, the sink workers and the
        # collection's refresh worker. A lock rather than a queue: the writes are
        # small and buffered, and it keeps `seq` in emission order.
        self._lock = threading.Lock()
        self._seq = 0
        self._file = None
        # Records written while which file they belong to is still undecided.
        # None means writing straight through, which is the usual state.
        self._held: list[tuple[Record, float]] | None = None
        if path is not None:
            self._open(path)

    @property
    def path(self) -> Path | None:
        return self._path

    def elapsed(self, monotonic: float) -> float:
        """Journal time for a moment already read off the monotonic clock."""
        return round(monotonic - self._epoch, 3)

    def write(self, record: Record) -> None:
        self._log.log(record.level, "%s", record.message())
        if self._file is None:
            return
        with self._lock:
            t = self._clock() - self._epoch
            if self._held is not None:
                self._held.append((record, t))
                return
            self._emit(record, t)

    # -- files ----------------------------------------------------------------

    def hold(self) -> None:
        """Park records rather than writing them, until a file is chosen.

        Journaling to a file that a later record may prove to be the wrong
        one is the alternative, and it cannot be taken back.
        """
        with self._lock:
            if self._file is not None and self._held is None:
                self._held = []

    def commit(self) -> None:
        """Write everything held into the file already open."""
        with self._lock:
            self._release()

    def rotate(
        self, path: Path, *, last: Record | None = None, first: Record | None = None
    ) -> None:
        """Continue in ``path``: close the open file, open that one, and move
        the held records across.

        ``last`` closes out the file being left and ``first`` opens the new
        one, both written past the hold so they bracket the records rather
        than following them.
        """
        with self._lock:
            if last is not None:
                self._log.log(last.level, "%s", last.message())
                self._emit(last, self._clock() - self._epoch)
            if self._file is not None:
                self._file.close()
            self._seq = 0
            self._open(path)
            if first is not None:
                self._log.log(first.level, "%s", first.message())
                self._emit(first, self._clock() - self._epoch)
            self._release()

    def rename(self, path: Path) -> None:
        """Rename the open file; the handle follows it."""
        with self._lock:
            if self._file is None or self._path is None or path == self._path:
                return
            self._path.rename(path)
            self._path = path

    def close(self) -> None:
        with self._lock:
            self._release()
            if self._file is not None:
                self._file.close()
                self._file = None

    # -- internals; the caller holds the lock ---------------------------------

    def _open(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._file = path.open("a", encoding="utf-8")

    def _emit(self, record: Record, t: float) -> None:
        if self._file is None:
            return
        self._seq += 1
        self._file.write(dumps(entry(record, seq=self._seq, t=t)) + "\n")
        self._file.flush()

    def _release(self) -> None:
        held, self._held = self._held, None
        for record, t in held or ():
            self._emit(record, t)


# Length of the leading timestamp every journal is named with.
_STAMP_LEN = len("20260728-211558")


def named(path: Path) -> bool:
    """Whether a journal is named for the record it holds."""
    return len(path.stem) > _STAMP_LEN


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


# The journal is a module-level singleton, the way `logging` already is
# throughout this codebase: nearly every module writes records, and threading
# an instance through every constructor would be all noise. Unconfigured, it
# degrades to logging only.
_journal = Journal()


def configure(
    path: Path | None,
    *,
    clock: Callable[[], float] = time.monotonic,
    logger: logging.Logger | None = None,
) -> Journal:
    """Install the process journal. ``path`` of ``None`` logs without a file."""
    global _journal
    _journal.close()
    _journal = Journal(path, clock=clock, logger=logger)
    return _journal


def current() -> Journal:
    return _journal


def hold() -> None:
    _journal.hold()


def commit() -> None:
    _journal.commit()


def rotate(
    path: Path, *, last: Record | None = None, first: Record | None = None
) -> None:
    _journal.rotate(path, last=last, first=first)


def rename(path: Path) -> None:
    _journal.rename(path)


def write(record: Record) -> None:
    _journal.write(record)


def elapsed(monotonic: float) -> float:
    return _journal.elapsed(monotonic)


def close() -> None:
    _journal.close()
