from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, TextIO

from .entries import Elapsed, Entry, detail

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
        self._sync_every_s = sync_every_s
        self._synced_at = time.monotonic()
        self._syncing = threading.Lock()
        self._clock = clock
        self._origin = clock()
        self._lock = threading.Lock()
        self._seq = 0
        self._open_file: _OpenFile | None = None
        self._unwritable = False
        self._held: list[_HeldEntry] | None = None
        self._once_keys: set[Hashable] = set()

    @property
    def path(self) -> Path | None:
        return None if self._open_file is None else self._open_file.path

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
        if self._open_file is None and self._held is None:
            return
        with self._lock:
            t = self._now()
            if self._held is not None:
                # Which file the entry goes to is unsettled, so the keys to
                # check it against are too. ``_write_held`` checks them.
                self._held.append(_HeldEntry(entry=entry, t=t, once_key=once_key))
                return
            if not _first_time(self._once_keys, once_key):
                return
            self._emit(entry, t)

    def hold(self) -> None:
        """Holds what is written from here on, also with no file open, because a
        rotate may open the file it goes to."""
        with self._lock:
            if self._held is None:
                self._held = []
            self._sync()

    def snapshot(self) -> JournalSnapshot | None:
        """The open file as a commit now would leave it, without committing
        the held entries. None while no file is open. The file is read outside
        the lock, up to its length under the lock, so writes go on meanwhile
        and a commit or rename in between leaves the snapshot unchanged."""
        with self._lock:
            if (open_file := self._open_file) is None:
                return None
            reader = open_file.path.open("rb")
            length = os.fstat(open_file.file.fileno()).st_size
            held_lines = self._lines_a_commit_would_add()
        with reader:
            written = reader.read(length).decode("utf-8").splitlines()
        return JournalSnapshot(open_file.path, (*written, *held_lines))

    def _lines_a_commit_would_add(self) -> list[str]:
        released = _first_times(self._held or (), set(self._once_keys))
        return [
            dumps(line(held.entry, seq=seq, t=held.t))
            for seq, held in enumerate(released, start=self._seq + 1)
        ]

    def commit(self) -> None:
        with self._lock:
            self._write_held()
            self._sync()

    def rotate(
        self,
        path: Path,
        *,
        first_entry: Entry,
        last_entry: Entry | None = None,
    ) -> None:
        """Leaves no file open where ``path`` cannot be written."""
        with self._lock:
            # last_entry and first_entry go past the hold, so they bracket the
            # held entries rather than following them.
            if last_entry is not None:
                self._record(last_entry)
            self._close_file()
            self._seq = 0
            self._once_keys.clear()
            self._open(path)
            self._record(first_entry)
            self._write_held()
            self._sync()
            if self._open_file is not None:
                self._unwritable = False

    def _record(self, entry: Entry) -> None:
        _log(entry)
        self._emit(entry, self._now())

    def _now(self) -> float:
        return self._clock() - self._origin

    def _open(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._open_file = _OpenFile(path, path.open("a", encoding="utf-8"))
        except OSError as error:
            self._go_on_without_a_file(path, error)

    def _go_on_without_a_file(self, path: Path, error: OSError) -> None:
        self._close_file()
        if not self._unwritable:
            # Logged alone, because an entry would go to the file that failed.
            logger.error(
                "Cannot write the journal; the process goes on without one%s",
                detail(path=path, error=repr(error)),
            )
        self._unwritable = True

    def rename(self, path: Path) -> None:
        with self._lock:
            if (open_file := self._open_file) is None or path == open_file.path:
                return
            open_file.path.rename(path)
            self._open_file = replace(open_file, path=path)

    def close(self) -> None:
        with self._lock:
            self._write_held()
            self._close_file()

    def _close_file(self) -> None:
        if (open_file := self._open_file) is not None:
            self._sync()
            self._open_file = None
            # Closing flushes again what a failed write left unflushed.
            with contextlib.suppress(OSError):
                open_file.file.close()

    def _write_held(self) -> None:
        held_entries, self._held = self._held, None
        for held in _first_times(held_entries or (), self._once_keys):
            self._emit(held.entry, held.t)

    def _emit(self, entry: Entry, t: float) -> None:
        if (open_file := self._open_file) is None:
            return
        self._seq += 1
        try:
            open_file.file.write(dumps(line(entry, seq=self._seq, t=t)) + "\n")
            open_file.file.flush()
        except OSError as error:
            self._go_on_without_a_file(open_file.path, error)
            return
        self._sync_if_due()

    def _sync_if_due(self) -> None:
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
        if self._sync_every_s is None or self._open_file is None:
            if release is not None:
                release.release()
            return
        self._synced_at = time.monotonic()
        try:
            descriptor = os.dup(self._open_file.file.fileno())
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
class _OpenFile:
    path: Path
    file: TextIO


@dataclass(frozen=True)
class JournalSnapshot:
    path: Path
    lines: tuple[str, ...]


@dataclass(frozen=True)
class _HeldEntry:
    entry: Entry
    t: float
    once_key: Hashable | None


def _first_times(
    held_entries: Iterable[_HeldEntry], once_keys: set[Hashable]
) -> Iterator[_HeldEntry]:
    """Adds each key it lets through to ``once_keys``."""
    return (held for held in held_entries if _first_time(once_keys, held.once_key))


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
