from __future__ import annotations

import asyncio
from asyncio import FIRST_COMPLETED
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from .. import journal
from ..journal import entries
from . import Pcm
from .wav import WavWriter


class Recorder:
    """Saves the device's blocks to a recording for as long as one was asked
    for, one recording at a time. A recording is a journal file's companion, so
    none is made while no journal files are written."""

    def __init__(self, sample_rate: int, channels: int):
        self._sample_rate = sample_rate
        self._channels = channels
        # Swapped on the loop and read on PortAudio's thread. A single store of
        # a reference needs no lock.
        self._writer: WavWriter | None = None
        self._active: _Active | None = None
        self._closed = False

    def on_block(self, block: Pcm) -> None:
        """Runs on PortAudio's own thread, so it must not block or log."""
        writer = self._writer
        if writer is not None:
            writer.on_block(block)

    async def __aenter__(self) -> Self:
        return self

    def record(self, record_s: float) -> RecordingInProgress | RecordingRefused:
        journal.write(entries.RecordingRequested(record_s=record_s))
        started = self._started(record_s)
        if isinstance(started, RecordingRefused):
            return started.journaled()
        return started

    def _started(self, record_s: float) -> RecordingInProgress | RecordingRefused:
        if self._closed:
            return RecordingRefused("stopping", "the process is stopping")
        if self._active is not None:
            return RecordingRefused(
                "recording",
                f"already recording to {self._active.recording.path} "
                f"for another {self._active.remaining_s():.0f} s",
            )
        if not 0 < record_s <= _MAX_RECORD_S:
            return RecordingRefused(
                "duration", f"a recording lasts up to {_MAX_RECORD_S:g} s"
            )
        try:
            recording = journal.open_recording()
        except OSError as error:
            return RecordingRefused("unwritable", str(error))
        if recording is None:
            return RecordingRefused("journal_off", "[journal] enabled is off")
        return self._start(recording, record_s)

    def _start(
        self, recording: journal.Recording, record_s: float
    ) -> RecordingInProgress:
        stop = asyncio.Event()
        # Set before the task starts, so no block between this request and the
        # task's first step is lost.
        self._writer = WavWriter(recording, self._sample_rate, self._channels)
        finished = asyncio.create_task(
            self._run(self._writer, recording, record_s, stop), name="recording"
        )
        self._active = _Active(
            recording=recording,
            ends_at=asyncio.get_running_loop().time() + record_s,
            stop=stop,
            finished=finished,
        )
        return RecordingInProgress(recording.path, record_s, finished)

    async def _run(
        self,
        writer: WavWriter,
        recording: journal.Recording,
        record_s: float,
        stop: asyncio.Event,
    ) -> RecordingSaved | RecordingFailed:
        try:
            async with writer:
                try:
                    await _first_of(stop.wait(), writer.ended(), timeout_s=record_s)
                finally:
                    # Before the writer drains, so its queue stops growing.
                    self._writer = None
        finally:
            self._active = None
        if writer.failure is not None:
            return RecordingFailed(writer.failure)
        return RecordingSaved(recording.path)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Saves a recording still running, cut short."""
        self._closed = True
        if (active := self._active) is not None:
            active.stop.set()
            await asyncio.wait([active.finished])


_MAX_RECORD_S = 3600.0


class ReplayRecorder(Recorder):
    """Refuses every request, because a replay has no device to record."""

    def __init__(self) -> None:
        super().__init__(sample_rate=0, channels=0)

    def _started(self, record_s: float) -> RecordingInProgress | RecordingRefused:
        return RecordingRefused("no_device", "a replay has no device")


async def _first_of(*awaitables: Coroutine[Any, Any, Any], timeout_s: float) -> None:
    tasks = [asyncio.create_task(awaitable) for awaitable in awaitables]
    try:
        await asyncio.wait(tasks, timeout=timeout_s, return_when=FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()


@dataclass(frozen=True)
class RecordingStarted:
    path: Path
    """The name at the start, which changes with the journal's."""
    record_s: float


@dataclass(frozen=True)
class RecordingInProgress(RecordingStarted):
    finished: asyncio.Task[RecordingSaved | RecordingFailed]


@dataclass(frozen=True)
class RecordingRefused:
    reason: str
    detail: str

    def journaled(self) -> Self:
        journal.write(entries.RecordingRefused(reason=self.reason, detail=self.detail))
        return self


@dataclass(frozen=True)
class RecordingSaved:
    path: Path


@dataclass(frozen=True)
class RecordingFailed:
    detail: str


@dataclass(frozen=True)
class _Active:
    recording: journal.Recording
    ends_at: float
    stop: asyncio.Event
    finished: asyncio.Task[RecordingSaved | RecordingFailed]

    def remaining_s(self) -> float:
        return max(0.0, self.ends_at - asyncio.get_running_loop().time())
