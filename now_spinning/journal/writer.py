from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from .entries import Elapsed, Entry

logger = logging.getLogger("now_spinning")
RESERVED = frozenset({"seq", "t", "kind"})


class JournalFile:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sync_every_s: float | None = None,
    ):
        """``sync_every_s`` paces the fsync that puts written entries on disk,
        on the wall's time rather than ``clock``, which a replay runs fast.
        None leaves them to the OS, which loses its last seconds to a pulled
        plug."""
        self._path: Path | None = None
        self._sync_every_s = sync_every_s
        self._synced_at = time.monotonic()
        self._syncing = threading.Lock()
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

    def now(self) -> float:
        """The time base, as an entry written now would be stamped."""
        return self._now()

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
            t = self._now()
            if self._parked is not None:
                # Which file the entry goes to is unsettled, so the keys to
                # check it against are too. ``_release`` checks them.
                self._parked.append(_Parked(entry=entry, t=t, once_key=once_key))
                return
            if not _first_time(self._once_keys, once_key):
                return
            self._emit(entry, t)

    def hold(self) -> None:
        with self._lock:
            if self._file is not None and self._parked is None:
                self._parked = []
            self._sync()

    def snapshot(self) -> JournalSnapshot | None:
        """The open file as a commit now would leave it, without committing
        the held entries. None while no file is open."""
        with self._lock:
            if self._file is None or self._path is None:
                return None
            lines = self._path.read_text(encoding="utf-8").splitlines()
            released = _first_times(self._parked or (), set(self._once_keys))
            lines.extend(
                dumps(line(parked.entry, seq=seq, t=parked.t))
                for seq, parked in enumerate(released, start=self._seq + 1)
            )
            return JournalSnapshot(self._path, tuple(lines))

    def commit(self) -> None:
        with self._lock:
            self._release()
            self._sync()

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
                self._sync()
                self._file.close()
            self._seq = 0
            self._once_keys.clear()
            self._open(path)
            if first_entry is not None:
                self._record(first_entry)
            self._release()
            self._sync()

    def _record(self, entry: Entry) -> None:
        _log(entry)
        self._emit(entry, self._now())

    def _now(self) -> float:
        return self._clock() - self._origin

    def _open(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        self._file = path.open("a", encoding="utf-8")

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
                self._sync()
                self._file.close()
                self._file = None

    def _release(self) -> None:
        parked_entries, self._parked = self._parked, None
        for parked in _first_times(parked_entries or (), self._once_keys):
            self._emit(parked.entry, parked.t)

    def _emit(self, entry: Entry, t: float) -> None:
        if self._file is None:
            return
        self._seq += 1
        self._file.write(dumps(line(entry, seq=self._seq, t=t)) + "\n")
        self._file.flush()
        if (
            self._sync_every_s is not None
            and time.monotonic() - self._synced_at >= self._sync_every_s
            and self._syncing.acquire(blocking=False)
        ):
            self._sync(release=self._syncing)

    def _sync(self, *, release: threading.Lock | None = None) -> None:
        """Puts the file on disk from a daemon thread, because an fsync waits
        on the SD card and a hung one must not hold the loop or the exit.
        The thread syncs a duplicate descriptor, so a rotate closing the file
        meanwhile leaves it valid. ``release`` is the paced sync's lock, which
        keeps a hung card from gathering a thread per interval; a sync at a
        boundary takes none, so one still running never skips it."""
        if self._sync_every_s is None or self._file is None:
            if release is not None:
                release.release()
            return
        self._synced_at = time.monotonic()
        try:
            descriptor = os.dup(self._file.fileno())
        except OSError:
            if release is not None:
                release.release()
            return
        threading.Thread(
            target=_fsync_and_close, args=(descriptor, release), daemon=True
        ).start()


def _fsync_and_close(descriptor: int, release: threading.Lock | None) -> None:
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
        if release is not None:
            release.release()


@dataclass(frozen=True)
class JournalSnapshot:
    path: Path
    lines: tuple[str, ...]


@dataclass(frozen=True)
class _Parked:
    entry: Entry
    t: float
    once_key: Hashable | None


def _first_times(
    parked_entries: Iterable[_Parked], once_keys: set[Hashable]
) -> Iterator[_Parked]:
    """Adds each key it lets through to ``once_keys``."""
    return (
        parked for parked in parked_entries if _first_time(once_keys, parked.once_key)
    )


def _first_time(once_keys: set[Hashable], once_key: Hashable | None) -> bool:
    if once_key is None:
        return True
    if once_key in once_keys:
        return False
    once_keys.add(once_key)
    return True


def _log(entry: Entry) -> None:
    # Rendering costs more than the level check, and a production terminal
    # drops every debug entry.
    if logger.isEnabledFor(entry.log_level):
        logger.log(entry.log_level, "%s", entry.message())


def dumps(raw_line: dict[str, Any]) -> str:
    return json.dumps(raw_line, default=str)


def line(entry: Entry, *, seq: int, t: float) -> dict[str, Any]:
    named = ((f.name, getattr(entry, f.name)) for f in fields(entry))
    written = {key: value for key, value in named if value is not None}
    return {"seq": seq, "t": round(t, 3), "kind": entry.kind, **written}
