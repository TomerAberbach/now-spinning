"""Write journal records to JSONL and render them to the terminal log.

One object owns both halves so they cannot drift: ``write`` serializes the
record's fields to the file and hands its ``message()`` to the logger.

The file is never filtered by log level. ``-v`` decides what reaches the
terminal; a production session still journals every debug-level decision,
which is the whole reason the journal exists.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime
from enum import Enum
from pathlib import Path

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
        return list(value)
    return str(value)


def entry(record: Record, *, seq: int, t: float) -> dict:
    """One record as it appears on a journal line, reserved keys first.

    Fields that are ``None`` are left out rather than written as nulls: they
    mean "not applicable" everywhere in the schema, a reader reaches them
    through ``.get`` either way, and on the level trace — most of a journal's
    bulk — the two always-null telemetry fields are a fifth of each record.
    """
    fields = {key: value for key, value in asdict(record).items() if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": record.kind, **fields}


def dumps(line: dict) -> str:
    return json.dumps(line, default=_encode)


class Journal:
    """A session's record file, plus its rendering to the log.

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
        # collection refresher. A lock rather than a queue: the writes are
        # small and buffered, and it keeps `seq` in emission order.
        self._lock = threading.Lock()
        self._seq = 0
        self._file = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("a", encoding="utf-8")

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
            self._seq += 1
            line = entry(record, seq=self._seq, t=self._clock() - self._epoch)
            self._file.write(dumps(line) + "\n")
            self._file.flush()

    def close(self) -> None:
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None


def prune(directory: Path, keep: int) -> None:
    """Delete all but the newest ``keep`` journals.

    Names are timestamps, so lexical order is chronological.
    """
    if not directory.is_dir():
        return
    journals = sorted(directory.glob("*.jsonl"))
    for stale in journals[: max(0, len(journals) - keep)]:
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


def write(record: Record) -> None:
    _journal.write(record)


def elapsed(monotonic: float) -> float:
    return _journal.elapsed(monotonic)


def close() -> None:
    _journal.close()
