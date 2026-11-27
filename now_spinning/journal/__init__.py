from __future__ import annotations

import time
from collections.abc import Callable, Hashable
from datetime import datetime
from pathlib import Path
from typing import Any

from ..clock import utc_now
from . import entries
from .entries import Elapsed, Entry
from .segments import JournalSegmenter, NamedRelease, Recording
from .writer import JournalFile, JournalSnapshot

__all__ = [
    "Elapsed",
    "JournalSnapshot",
    "NamedRelease",
    "Recording",
    "close",
    "configure",
    "elapsed",
    "identified",
    "observe",
    "open_recording",
    "path",
    "playback_began",
    "playback_ended",
    "set_clock",
    "snapshot",
    "start",
    "stop",
    "unidentified",
    "write",
    "write_once",
]


def start(
    directory: Path,
    at: datetime,
    *,
    keep: int,
    version: str,
    config: dict[str, Any],
    clock: Callable[[], float] = time.monotonic,
    wall_clock: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    sync_every_s: float | None = None,
) -> None:
    global _segmenter
    configure(clock=clock, sync_every_s=sync_every_s)
    _segmenter = JournalSegmenter(
        _journal,
        directory,
        at,
        keep=keep,
        version=version,
        config=config,
        wall_clock=wall_clock,
        monotonic=monotonic,
    )


def configure(
    *,
    clock: Callable[[], float] = time.monotonic,
    sync_every_s: float | None = None,
) -> None:
    global _journal, _segmenter
    _journal.close()
    _journal = JournalFile(clock=clock, sync_every_s=sync_every_s)
    _segmenter = None


def stop(reason: str, *, error: str | None = None) -> None:
    """Writes the entry that ends what ``start`` began, then closes."""
    _journal.write(entries.ProcessStopped(reason=reason, error=error))
    close()


def close() -> None:
    _journal.close()


def set_clock(clock: Callable[[], float]) -> None:
    _journal.set_clock(clock)


def path() -> Path | None:
    return _journal.path


def write(entry: Entry) -> None:
    _journal.write(entry)
    _tell_observers(entry)


def write_once(once_key: Hashable, entry: Entry) -> None:
    """Write ``entry`` unless ``once_key`` was already written to the open file."""
    _journal.write_once(once_key, entry)
    _tell_observers(entry)


def _tell_observers(entry: Entry) -> None:
    for observer in _observers:
        observer(entry)


def observe(observer: Callable[[Entry], None]) -> Callable[[], None]:
    """Calls ``observer`` with each entry written through this module, files or
    no files, until the returned function is called. ``observer`` runs on the
    writer's thread, so it must neither block nor raise."""
    global _observers
    _observers = (*_observers, observer)

    def stop_observing() -> None:
        global _observers
        _observers = tuple(one for one in _observers if one is not observer)

    return stop_observing


_observers: tuple[Callable[[Entry], None], ...] = ()


def elapsed(monotonic: float) -> Elapsed:
    return _journal.elapsed(monotonic)


def snapshot() -> JournalSnapshot | None:
    """The open file with its held entries, which stay held. None while no
    journal files are written. Reads the file, so it blocks."""
    return _journal.snapshot()


_journal = JournalFile()


def playback_began() -> None:
    if _segmenter is not None:
        _segmenter.playback_began()


def identified(named_release: NamedRelease) -> None:
    if _segmenter is not None:
        _segmenter.identified(named_release)


def unidentified() -> None:
    if _segmenter is not None:
        _segmenter.unidentified()


def playback_ended(*, played: bool) -> None:
    if _segmenter is not None:
        _segmenter.playback_ended(played=played)


def open_recording() -> Recording | None:
    """A new file named after the open journal and renamed along with it, or
    None while no journal files are written."""
    if _segmenter is None:
        return None
    return _segmenter.open_recording()


_segmenter: JournalSegmenter | None = None
