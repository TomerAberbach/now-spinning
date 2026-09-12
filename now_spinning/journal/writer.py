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
    entry: Entry
    t: float
    once: Hashable | None


RESERVED = frozenset({"seq", "t", "kind"})


def line(entry: Entry, *, seq: int, t: float) -> dict[str, Any]:
    named = ((f.name, getattr(entry, f.name)) for f in fields(entry))
    written = {key: value for key, value in named if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": entry.kind, **written}


def dumps(line: dict[str, Any]) -> str:
    return json.dumps(line, default=str)


def _log(entry: Entry) -> None:
    log.log(entry.level, "%s", entry.message())


class JournalFile:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._path: Path | None = None
        self._clock = clock
        self._origin = clock()
        self._lock = threading.Lock()
        self._seq = 0
        self._file = None
        self._held: list[_Parked] | None = None
        self._once: set[Hashable] = set()

    @property
    def path(self) -> Path | None:
        return self._path

    def elapsed(self, monotonic: float) -> Elapsed:
        return Elapsed(round(monotonic - self._origin, 3))

    def set_clock(self, clock: Callable[[], float]) -> None:
        with self._lock:
            self._clock = clock
            self._origin = clock()

    def write(self, entry: Entry) -> None:
        self._write(entry, once=None)

    def write_once(self, key: Hashable, entry: Entry) -> None:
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

    def hold(self) -> None:
        with self._lock:
            if self._file is not None and self._held is None:
                self._held = []

    def commit(self) -> None:
        with self._lock:
            self._release()

    def rotate(
        self, path: Path, *, last: Entry | None = None, first: Entry | None = None
    ) -> None:
        with self._lock:
            # last and first go past the hold, so they bracket the held
            # entries rather than following them.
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

    def _now(self) -> float:
        return self._clock() - self._origin

    def _record(self, entry: Entry) -> None:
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
                # A rotate cleared the keys with the file it left, and these
                # entries are landing in the new one.
                self._once.add(parked.once)
            self._emit(parked.entry, parked.t)
