from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import StrEnum
from types import TracebackType
from typing import Self

from . import journal
from .journal import entries
from .journal.entries import Entry


class IdentifyProgress(StrEnum):
    ASKING = "asking"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NOT_IN_COLLECTION = "not_in_collection"
    UNRECOGNIZED = "unrecognized"
    REFUSED = "refused"
    NO_ANSWER = "no_answer"
    """The call was cancelled, failed or went unanswered."""
    GAVE_UP = "gave_up"


@dataclass(frozen=True)
class AudioState:
    turntable: str = "idle"
    level_dbfs: float | None = None
    """As last journaled, and None before the first."""
    floor_dbfs: float | None = None
    dropped_blocks: int = 0
    identify: IdentifyProgress | None = None
    """Of this playback's last identify, and None before its first."""


@dataclass(frozen=True)
class LiveState:
    """What the process is doing now."""

    audio: AudioState = AudioState()


def after(live_state: LiveState, entry: Entry) -> LiveState:
    return replace(live_state, audio=_audio_after(live_state.audio, entry))


def _audio_after(audio: AudioState, entry: Entry) -> AudioState:
    if (progress := _IDENTIFY_PROGRESS.get(type(entry))) is not None:
        return replace(audio, identify=progress)
    match entry:
        case entries.TurntableTransitioned():
            return replace(
                audio,
                turntable=entry.to_state,
                level_dbfs=entry.level_dbfs,
                floor_dbfs=entry.floor,
                identify=(
                    None if entry.to_state == "idle" else _unanswered(audio.identify)
                ),
            )
        case entries.Levels(dbfs=dbfs, floor=floor):
            return replace(audio, level_dbfs=dbfs[-1], floor_dbfs=floor)
        case entries.AudioDroppedBlocks(total=total):
            return replace(audio, dropped_blocks=total)
        case (
            entries.IdentifyScheduled()
            | entries.IdentifyDeferred()
            | entries.IdentifyReturned(recognized=False)
            | entries.OffloadStale(task="identify")
            | entries.OffloadTimedOut(task="identify")
            | entries.OffloadFailed(task="identify")
        ):
            return replace(audio, identify=_unanswered(audio.identify))
        case _:
            return audio


def _unanswered(identify: IdentifyProgress | None) -> IdentifyProgress | None:
    """A call still out when what follows it happens was not answered."""
    if identify is IdentifyProgress.ASKING:
        return IdentifyProgress.NO_ANSWER
    return identify


_IDENTIFY_PROGRESS: dict[type[Entry], IdentifyProgress] = {
    entries.IdentifyRequest: IdentifyProgress.ASKING,
    entries.IdentifyAccepted: IdentifyProgress.ACCEPTED,
    entries.IdentifyBelowMinConfidence: IdentifyProgress.REJECTED,
    entries.IdentifyRejectedCredit: IdentifyProgress.REJECTED,
    entries.IdentifyRejectedUnreachable: IdentifyProgress.REJECTED,
    entries.IdentifyNotInCollection: IdentifyProgress.NOT_IN_COLLECTION,
    entries.IdentifyUnrecognized: IdentifyProgress.UNRECOGNIZED,
    entries.IdentifyRefused: IdentifyProgress.REFUSED,
    entries.IdentifyGaveUp: IdentifyProgress.GAVE_UP,
}


class LiveObserver:
    """Keeps the live state from the entries the process journals."""

    def __init__(self, *, heartbeat_s: float = 10.0):
        self._heartbeat_s = heartbeat_s
        self._live_state = LiveState()
        self._changes: set[asyncio.Event] = set()
        self._stop_observing: Callable[[], None] | None = None

    async def __aenter__(self) -> Self:
        loop = asyncio.get_running_loop()

        def observe(entry: Entry) -> None:
            # Entries are written from threads too, and one left behind can
            # outlive the loop.
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(self._apply, entry)

        self._stop_observing = journal.observe(observe)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._stop_observing is not None:
            self._stop_observing()

    def _apply(self, entry: Entry) -> None:
        live_state = after(self._live_state, entry)
        if live_state == self._live_state:
            return
        self._live_state = live_state
        for changed in self._changes:
            changed.set()

    async def watch(self) -> AsyncGenerator[LiveState, None]:
        """The state now, then at each change. A slow reader misses the states
        between. The state is repeated every heartbeat, so a reader that has
        gone is found out."""
        changed = asyncio.Event()
        self._changes.add(changed)
        try:
            while True:
                changed.clear()
                yield self._live_state
                try:
                    await asyncio.wait_for(changed.wait(), self._heartbeat_s)
                except TimeoutError:
                    pass
        finally:
            self._changes.discard(changed)
