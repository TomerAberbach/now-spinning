from __future__ import annotations

import threading
import time
import wave
from collections.abc import Callable

import numpy as np

from . import Pcm
from .capture import AudioSource


class FileSource(AudioSource):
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
