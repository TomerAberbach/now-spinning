from __future__ import annotations

import asyncio
import queue
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Self

import numpy as np

from .. import journal
from ..journal import entries
from ..thread import to_thread
from . import Pcm
from .source import AudioSource


class WavAudioSource(AudioSource):
    def __init__(
        self,
        path: str,
        *,
        loop: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._clock = clock
        with wave.open(path, "rb") as wav:
            self.sample_rate = wav.getframerate()
            self.channels = wav.getnchannels()
            sampwidth = wav.getsampwidth()
            raw = wav.readframes(wav.getnframes())

        if sampwidth != 2:
            raise ValueError(f"Only 16-bit WAV is supported (got {sampwidth * 8}-bit)")

        data = np.frombuffer(raw, dtype="<i2").reshape(-1, self.channels)
        self._data = data
        self._total = data.shape[0]
        self._loop = loop
        self._start_time: float | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            self._start_time = self._clock()

    def stop(self) -> None:
        with self._lock:
            self._start_time = None

    @property
    def finished(self) -> bool:
        with self._lock:
            return self._playhead() >= self._total and not self._loop

    def _playhead(self) -> int:
        if self._start_time is None:
            return 0
        elapsed = self._clock() - self._start_time
        return int(elapsed * self.sample_rate)

    def read_latest(self, frames: int) -> Pcm:
        with self._lock:
            head = self._playhead()
        if self._loop and self._total > 0:
            head %= self._total
            if frames >= self._total:
                return self._data.copy()
            start = (head - frames) % self._total
            if start < head:
                return self._data[start:head].copy()
            # vstack allocates, so no copy is needed here or for the pad below.
            return np.vstack([self._data[start:], self._data[:head]])
        end = min(head, self._total)
        start = max(0, end - frames)
        window = self._data[start:end]
        if window.shape[0] < frames:
            pad = np.zeros((frames - window.shape[0], self.channels), dtype=np.int16)
            return np.vstack([pad, window]) if window.size else pad
        return window.copy()


_DRAIN_GRACE_S = 5.0


# Blocks arrive on PortAudio's callback thread, which cannot reach the loop, so
# the queue is a thread-safe ``queue.Queue`` rather than an asyncio one, and one
# thread of its own drains it to disk.
class WavWriter:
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
            journal.write(entries.WavStarted(path=str(self._path)))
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
                    entries.WavFailed(path=str(self._path), detail=str(failure))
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
                    journal.write(entries.WavFirstBlock(path=str(self._path)))
                if block.ndim == 1:
                    block = block.reshape(-1, 1)
                wav.writeframes(block.astype("<i2").tobytes())
        journal.write(entries.WavStopped(path=str(self._path)))
