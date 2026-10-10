from __future__ import annotations

import asyncio
import contextlib
import queue
import threading
import time
import wave
from collections.abc import Callable
from types import TracebackType
from typing import Self

import numpy as np

from .. import journal
from ..journal import Recording, entries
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
        with wave.open(path, "rb") as wav:
            self.sample_rate = wav.getframerate()
            self.channels = wav.getnchannels()
            self._data = _read_frames(wav)
        self._total = self._data.shape[0]
        self._loop = loop
        self._clock = clock
        self._start_time: float | None = None

    async def __aenter__(self) -> Self:
        self._start_time = self._clock()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._start_time = None

    @property
    def finished(self) -> bool:
        return self._playhead() >= self._total and not self._loop

    def read_latest(self, frames: int) -> Pcm:
        played = self._playhead()
        if not self._loop or self._total == 0:
            played = min(played, self._total)
        latest = np.zeros((max(0, frames), self.channels), dtype=np.int16)
        # Filled backwards from its end, a slice at a time, because a looped
        # read can span the end of the file more than once.
        end = len(latest)
        while end > 0 and played > 0:
            stop = (played % self._total or self._total) if self._loop else played
            taken = min(end, stop)
            latest[end - taken : end] = self._data[stop - taken : stop]
            end -= taken
            played -= taken
        return latest

    def _playhead(self) -> int:
        if self._start_time is None:
            return 0
        elapsed = self._clock() - self._start_time
        return int(elapsed * self.sample_rate)


def _read_frames(wav: wave.Wave_read) -> Pcm:
    """Every whole frame, dropping a partial one at the end: a recording cut off by
    a power loss can end partway through a frame."""
    sampwidth = wav.getsampwidth()
    if sampwidth != 2:
        raise ValueError(f"Only 16-bit WAV is supported (got {sampwidth * 8}-bit)")
    channels = wav.getnchannels()
    raw = wav.readframes(wav.getnframes())
    whole = len(raw) - len(raw) % (sampwidth * channels)
    return np.frombuffer(raw[:whole], dtype="<i2").reshape(-1, channels)


class WavWriter:
    """Blocks arrive on PortAudio's callback thread, which cannot reach the loop, so
    the queue is a thread-safe ``queue.Queue`` rather than an asyncio one, and one
    thread of its own drains it to the recording, then closes it."""

    def __init__(
        self,
        recording: Recording,
        sample_rate: int,
        channels: int,
        *,
        max_queued_blocks: int = 600,
    ):
        """``max_queued_blocks`` is how far the disk may fall behind before blocks
        are dropped: a minute of 100 ms blocks by default."""
        self._recording = recording
        self._sample_rate = sample_rate
        self._channels = channels
        # Each block is queued with the frames dropped just before it.
        self._queue: queue.Queue[tuple[int, Pcm]] = queue.Queue(
            maxsize=max_queued_blocks
        )
        self._worker: asyncio.Task[None] | None = None
        self._stop = threading.Event()
        self._ended = threading.Event()
        # Read and written on PortAudio's thread alone.
        self._dropped_frames = 0
        self._failure: str | None = None

    @property
    def failure(self) -> str | None:
        return self._failure

    def on_block(self, block: Pcm) -> None:
        if self._ended.is_set():
            return
        try:
            self._queue.put_nowait(
                (self._dropped_frames, np.asarray(block, dtype=np.int16).copy())
            )
        except queue.Full:
            self._dropped_frames += len(block)
        else:
            self._dropped_frames = 0

    async def __aenter__(self) -> Self:
        if self._worker is None:
            self._stop.clear()
            self._ended.clear()
            self._worker = asyncio.create_task(
                to_thread(self._drain), name="wav-recorder"
            )
        return self

    async def ended(self) -> None:
        """Returns once the thread stops writing: when it fails, or after exit
        once it has drained."""
        if self._worker is not None:
            await asyncio.shield(self._worker)

    def _drain(self) -> None:
        try:
            self._write_out()
        except Exception as failure:
            self._failure = str(failure)
            journal.write(entries.WavFailed(path=self._path(), detail=str(failure)))
        finally:
            self._ended.set()

    def _write_out(self) -> None:
        with (
            contextlib.closing(self._recording),
            wave.open(self._recording.file, "wb") as wav,
        ):
            wav.setnchannels(self._channels)
            wav.setsampwidth(2)
            wav.setframerate(self._sample_rate)
            journal.write(entries.WavStarted(path=self._path()))
            while not (self._stop.is_set() and self._queue.empty()):
                try:
                    dropped_frames, block = self._queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                self._append(wav, dropped_frames, block)
        journal.write(entries.WavStopped(path=self._path()))

    def _append(self, wav: wave.Wave_write, dropped_frames: int, block: Pcm) -> None:
        # Journaled from this thread rather than from ``on_block``, which runs
        # on PortAudio's realtime thread.
        if self._recording.first_block_t is None:
            self._recording.first_block()
        if dropped_frames:
            self._pad(wav, dropped_frames)
        if block.ndim == 1:
            block = block.reshape(-1, 1)
        wav.writeframes(block.astype("<i2").tobytes())

    def _pad(self, wav: wave.Wave_write, frames: int) -> None:
        """Zeros in place of dropped frames keep every later sample at its place
        on the time base."""
        wav.writeframes(bytes(frames * self._channels * 2))
        journal.write(
            entries.WavPadded(path=self._path(), padded_s=frames / self._sample_rate)
        )

    def _path(self) -> str:
        """Read as each entry is written, because the recording is renamed with
        its journal."""
        return str(self._recording.path)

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
            self._worker = None


_DRAIN_GRACE_S = 5.0
