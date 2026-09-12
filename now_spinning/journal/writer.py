"""Write journal entries to JSONL and render them to the terminal log.

One object owns both halves so they cannot drift: ``write`` serializes the
entry's fields to the file and hands its ``message()`` to the logger.

The file is never filtered by log level. ``-v`` decides what reaches the
terminal; a production session still journals every debug-level decision,
which is the whole reason the journal exists.

A process writes a succession of files rather than one (see ``segments.py``),
so ``rotate`` moves to the next while ``hold``/``commit`` park the entries
written before it is known which file they belong to. Which file that is, and
what it is called, is the segmenter's decision; a journal is told. ``t`` is
unaffected: one origin spans the process, so a later file's entries simply
start further from zero, and every ``*_t`` field an entry contains stays
comparable with them.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from .entries import Elapsed, Entry

log = logging.getLogger("now_spinning")


@dataclass(frozen=True)
class _Parked:
    """An entry written during a hold, waiting for a file to be chosen."""

    entry: Entry
    t: float
    # The ``write_once`` key it was written under, which follows it into
    # whichever file it is written to.
    once: Hashable | None


# The keys every line leads with, which no entry declares as a field: the
# line's own coordinates.
RESERVED = frozenset({"seq", "t", "kind"})


def line(entry: Entry, *, seq: int, t: float) -> dict[str, Any]:
    """One entry as it appears on a journal line, ``RESERVED`` keys first.

    Fields that are ``None`` are left out rather than written as nulls: they
    mean "not applicable" everywhere in the schema, and a reader reaches them
    through ``.get`` either way.
    """
    named = ((f.name, getattr(entry, f.name)) for f in fields(entry))
    written = {key: value for key, value in named if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": entry.kind, **written}


def dumps(line: dict[str, Any]) -> str:
    return json.dumps(line, default=str)


def _log(entry: Entry) -> None:
    log.log(entry.level, "%s", entry.message())


class Journal:
    """A process's entry files, plus their rendering to the log.

    Until ``rotate`` opens one it logs only, which is what tests and the
    reporting subcommands get.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._path: Path | None = None
        self._clock = clock
        self._origin = clock()
        # Writes come from the analysis loop, the sink workers and the
        # collection's fetch worker. A lock rather than a queue: the writes are
        # small and buffered, and it keeps `seq` in emission order.
        self._lock = threading.Lock()
        self._seq = 0
        self._file = None
        # Entries written while which file they belong to is still undecided.
        # None means writing straight through, which is the usual state.
        self._held: list[_Parked] | None = None
        # What `write_once` has already written into the open file.
        self._once: set[Hashable] = set()

    @property
    def path(self) -> Path | None:
        return self._path

    def elapsed(self, monotonic: float) -> Elapsed:
        """Journal time for a moment already read off the monotonic clock."""
        return Elapsed(round(monotonic - self._origin, 3))

    def set_clock(self, clock: Callable[[], float]) -> None:
        """Read ``t`` from ``clock`` from here on, with its first reading as
        the origin.

        A replay drives the analysis on a clock of its own, and every moment
        it hands to ``elapsed`` is on that clock. Read against an origin off
        the real one, those moments are hours from the ``t`` beside them.
        """
        with self._lock:
            self._clock = clock
            self._origin = clock()

    def write(self, entry: Entry) -> None:
        self._write(entry, once=None)

    def write_once(self, key: Hashable, entry: Entry) -> None:
        """Write ``entry`` unless ``key`` has already been written to this file.

        The key is registered on the way in, so a second write under it is
        dropped whether or not a hold is open. A rotate clears the keys with
        the file it leaves, because a new file holds nothing of what earlier
        ones did and takes the entry again. An entry parked by a hold is
        placed after that clearing, so ``_release`` registers its key again
        in the file it is placed in.
        """
        self._write(entry, once=key)

    def _write(self, entry: Entry, *, once: Hashable | None) -> None:
        _log(entry)
        if self._file is None:
            return
        with self._lock:
            if once is not None:
                if once in self._once:
                    return
                self._once.add(once)
            t = self._now()
            if self._held is not None:
                self._held.append(_Parked(entry=entry, t=t, once=once))
                return
            self._emit(entry, t)

    # -- files ----------------------------------------------------------------

    def hold(self) -> None:
        """Park entries rather than writing them, until a file is chosen.

        Journaling to a file that a later entry may prove to be the wrong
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
        self, path: Path, *, last: Entry | None = None, first: Entry | None = None
    ) -> None:
        """Continue in ``path``: close the open file, open that one, and move
        the held entries across.

        ``last`` closes out the file being left and ``first`` opens the new
        one, both written past the hold so they bracket the entries rather
        than following them.
        """
        with self._lock:
            if last is not None:
                self._record(last)
            if self._file is not None:
                self._file.close()
            self._seq = 0
            self._once.clear()
            self._open(path)
            if first is not None:
                self._record(first)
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

    def _now(self) -> float:
        return self._clock() - self._origin

    def _record(self, entry: Entry) -> None:
        """Log ``entry`` and write it straight to the file, past any hold."""
        _log(entry)
        self._emit(entry, self._now())

    def _open(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._file = path.open("a", encoding="utf-8")

    def _emit(self, entry: Entry, t: float) -> None:
        if self._file is None:
            return
        self._seq += 1
        self._file.write(dumps(line(entry, seq=self._seq, t=t)) + "\n")
        self._file.flush()

    def _release(self) -> None:
        held, self._held = self._held, None
        for parked in held or ():
            if parked.once is not None:
                # A rotate emptied the once-keys of the file being left, and
                # these entries are being written to a new one. Their keys belong to
                # wherever they end up, or the new file would take the same
                # entry a second time.
                self._once.add(parked.once)
            self._emit(parked.entry, parked.t)
