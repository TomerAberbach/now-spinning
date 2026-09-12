"""Blocks arrive on PortAudio's callback thread, which cannot reach the loop, so
the queue is a thread-safe ``queue.Queue`` rather than an asyncio one, and one
thread of its own drains it to disk.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import wave
from pathlib import Path
from types import TracebackType
from typing import Self

import numpy as np

from .. import journal
from ..journal import entries
from ..thread import to_thread
from . import Pcm

_DRAIN_GRACE_S = 5.0


class WavRecorder:
    def __init__(self, path: str | Path, sample_rate: int, channels: int):
        self._path = Path(path)
        self._sample_rate = sample_rate
        self._channels = channels
        self._queue: queue.Queue[Pcm] = queue.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._stop = threading.Event()
        self._ended = threading.Event()
        self._anchored = False

    def on_block(self, block: Pcm) -> None:
        if self._ended.is_set():
            return
        self._queue.put(np.asarray(block, dtype=np.int16).copy())

    async def __aenter__(self) -> Self:
        if self._worker is None:
            self._stop.clear()
            self._ended.clear()
            self._worker = asyncio.create_task(
                to_thread(self._drain), name="wav-recorder"
            )
            journal.write(entries.RecordingStarted(path=str(self._path)))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._stop.set()
        if self._worker is not None:
            try:
                await asyncio.wait_for(self._worker, _DRAIN_GRACE_S)
            except TimeoutError:
                # The thread still owns the file and closes it on its own.
                pass
            except Exception as failure:
                journal.write(
                    entries.RecordingFailed(path=str(self._path), detail=str(failure))
                )
            self._worker = None

    def _drain(self) -> None:
        try:
            self._write_out()
        finally:
            self._ended.set()

    def _write_out(self) -> None:
        with wave.open(str(self._path), "wb") as wav:
            wav.setnchannels(self._channels)
            wav.setsampwidth(2)
            wav.setframerate(self._sample_rate)
            while not (self._stop.is_set() and self._queue.empty()):
                try:
                    block = self._queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                # Journaled from this thread rather than from ``on_block``, which
                # runs on PortAudio's realtime thread.
                if not self._anchored:
                    self._anchored = True
                    journal.write(entries.RecordingFirstBlock(path=str(self._path)))
                if block.ndim == 1:
                    block = block.reshape(-1, 1)
                wav.writeframes(block.astype("<i2").tobytes())
        journal.write(entries.RecordingStopped(path=str(self._path)))
