"""Write captured audio to a WAV file for offline replay and debugging.

Blocks arrive on the PortAudio callback thread, which must never touch disk;
``on_block`` copies into a queue, and a background thread streams the frames to
disk.
"""

from __future__ import annotations

import queue
import threading
import wave
from pathlib import Path

import numpy as np

from .. import journal
from ..journal import records


class WavRecorder:
    """Write int16 PCM blocks to a WAV file off the audio callback thread."""

    def __init__(self, path: str | Path, sample_rate: int, channels: int):
        self._path = Path(path)
        self._sample_rate = sample_rate
        self._channels = channels
        self._queue: queue.Queue[np.ndarray] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._anchored = False

    def on_block(self, block: np.ndarray) -> None:
        """Enqueue a copy of a captured block. Safe on the callback thread."""
        if not self._anchored:
            # The recorder starts before the analysis loop, so the file's
            # sample 0 is not journal time zero; anchor the two here.
            self._anchored = True
            journal.write(records.RecordingFirstBlock(path=str(self._path)))
        self._queue.put(np.asarray(block, dtype=np.int16).copy())

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="wav-recorder", daemon=True
        )
        self._thread.start()
        journal.write(records.RecordingStarted(path=str(self._path)))

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _run(self) -> None:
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
                if block.ndim == 1:
                    block = block.reshape(-1, 1)
                wav.writeframes(block.astype("<i2").tobytes())
        journal.write(records.RecordingStopped(path=str(self._path)))
