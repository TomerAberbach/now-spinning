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

logger = logging.getLogger("now_spinning")


@dataclass(frozen=True)
class _Parked:
    entry: Entry
    t: float
    once_key: Hashable | None


RESERVED = frozenset({"seq", "t", "kind"})


def line(entry: Entry, *, seq: int, t: float) -> dict[str, Any]:
    named = ((f.name, getattr(entry, f.name)) for f in fields(entry))
    written = {key: value for key, value in named if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": entry.kind, **written}


def dumps(raw_line: dict[str, Any]) -> str:
    return json.dumps(raw_line, default=str)


def _log(entry: Entry) -> None:
    # Rendering costs more than the level check, and a production terminal
    # drops every debug entry.
    if logger.isEnabledFor(entry.log_level):
        logger.log(entry.log_level, "%s", entry.message())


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
        self._parked: list[_Parked] | None = None
        self._once_keys: set[Hashable] = set()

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
        self._write(entry, once_key=None)

    def write_once(self, once_key: Hashable, entry: Entry) -> None:
        self._write(entry, once_key=once_key)

    def _write(self, entry: Entry, *, once_key: Hashable | None) -> None:
        _log(entry)
        if self._file is None:
            return
        with self._lock:
            if once_key is not None:
                if once_key in self._once_keys:
                    return
                self._once_keys.add(once_key)
            t = self._now()
            if self._parked is not None:
                self._parked.append(_Parked(entry=entry, t=t, once_key=once_key))
                return
            self._emit(entry, t)

    def hold(self) -> None:
        with self._lock:
            if self._file is not None and self._parked is None:
                self._parked = []

    def commit(self) -> None:
        with self._lock:
            self._release()

    def rotate(
        self,
        path: Path,
        *,
        last_entry: Entry | None = None,
        first_entry: Entry | None = None,
    ) -> None:
        with self._lock:
            # last_entry and first_entry go past the hold, so they bracket the
            # parked entries rather than following them.
            if last_entry is not None:
                self._record(last_entry)
            if self._file is not None:
                self._file.close()
            self._seq = 0
            self._once_keys.clear()
            self._open(path)
            if first_entry is not None:
                self._record(first_entry)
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
        parked_entries, self._parked = self._parked, None
        for parked in parked_entries or ():
            if parked.once_key is not None:
                # A rotate cleared the keys with the file it left, and these
                # entries are landing in the new one.
                self._once_keys.add(parked.once_key)
            self._emit(parked.entry, parked.t)
