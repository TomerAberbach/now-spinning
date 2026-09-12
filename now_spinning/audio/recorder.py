"""Write captured audio to a WAV file for offline replay and debugging.

Blocks arrive on the PortAudio callback thread, which must never touch disk;
``on_block`` copies into a queue, and a thread of its own streams the frames
to disk. The queue stays a thread-safe ``queue.Queue`` rather than an asyncio
one because the thread filling it is PortAudio's, which cannot reach the loop.

Draining is one long-lived thread rather than a hop per block: blocks arrive
ten times a second for the length of a side, and a thread apiece would be
thousands of them on the machine whose loop this is all meant to keep free.
It also keeps every write and the close on the same thread, so a shutdown
that runs out of patience cannot finalize the header underneath a write still
in progress.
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

# How long the exit waits for the queue to drain and the header to be
# finalized before leaving the thread to finish on its own.
_DRAIN_GRACE_S = 5.0


class WavRecorder:
    """Write int16 PCM blocks to a WAV file off the audio callback thread."""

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
        """Enqueue a copy of a captured block. Safe on the callback thread.

        Dropped once the drain thread has ended, whether it finished or
        failed, so a session whose file could not be opened does not queue
        copies of every block until shutdown.
        """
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
                # Only the waiting gave up; the thread still owns the file and
                # closes it on its own. A file that would not close in time is
                # not worth a failed exit.
                pass
            except Exception as failure:
                # The thread raised (an unwritable path, a full disk), so the
                # file was never saved. Journaled rather than raised, because
                # the session must still shut down.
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
            # Keep draining after stop() so queued blocks aren't lost.
            while not (self._stop.is_set() and self._queue.empty()):
                try:
                    block = self._queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                if not self._anchored:
                    # The recorder starts before the analysis loop, so the
                    # file's sample 0 is not journal time zero; anchor the two
                    # at the first block. Written from here rather than from
                    # where the block arrived, because that is PortAudio's
                    # realtime thread and formatting an entry and appending to
                    # a file is exactly what it must not do.
                    self._anchored = True
                    journal.write(entries.RecordingFirstBlock(path=str(self._path)))
                if block.ndim == 1:
                    block = block.reshape(-1, 1)
                wav.writeframes(block.astype("<i2").tobytes())
        journal.write(entries.RecordingStopped(path=str(self._path)))
