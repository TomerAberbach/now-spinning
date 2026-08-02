"""Replay a recorded WAV through the AudioSource interface for offline testing.

The analysis loop's reads advance the file in real time, so a recorded
side-of-vinyl plays through the whole pipeline exactly as a live device would,
minus the hardware.
"""

from __future__ import annotations

import threading
import time
import wave

import numpy as np

from . import Pcm, frames_for
from .capture import AudioSource


class FileSource(AudioSource):
    """An :class:`AudioSource` backed by a WAV file, advanced by wall-clock time.

    ``read_latest`` / ``read_seconds`` return the audio window that *would* have
    arrived by now, per a virtual playhead started by ``start``. Reading past
    the end yields silence.
    """

    def __init__(self, path: str, *, loop: bool = False):
        with wave.open(path, "rb") as wav:
            self.sample_rate = wav.getframerate()
            self.channels = wav.getnchannels()
            sampwidth = wav.getsampwidth()
            raw = wav.readframes(wav.getnframes())

        if sampwidth != 2:
            raise ValueError(f"Only 16-bit WAV is supported (got {sampwidth * 8}-bit)")

        data = np.frombuffer(raw, dtype="<i2").reshape(-1, self.channels)
        self._data = data.astype(np.int16)
        self._total = data.shape[0]
        self._loop = loop
        self._start_time: float | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            self._start_time = time.monotonic()

    def stop(self) -> None:
        with self._lock:
            self._start_time = None

    @property
    def stalled(self) -> bool:
        """A file always delivers; it runs out instead."""
        return False

    @property
    def dropped_blocks(self) -> int:
        """Nothing to drop: the audio is already in memory."""
        return 0

    @property
    def finished(self) -> bool:
        """True once the virtual playhead has passed the end (no-loop only)."""
        with self._lock:
            return self._playhead() >= self._total and not self._loop

    def _playhead(self) -> int:
        if self._start_time is None:
            return 0
        elapsed = time.monotonic() - self._start_time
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
            # The window straddles the loop point: file tail, then the head.
            # vstack returns a fresh array, so it needs no extra copy.
            return np.vstack([self._data[start:], self._data[:head]])
        end = min(head, self._total)
        start = max(0, end - frames)
        window = self._data[start:end]
        if window.shape[0] < frames:
            pad = np.zeros((frames - window.shape[0], self.channels), dtype=np.int16)
            # vstack/pad are freshly allocated; copy only the plain-slice case below.
            return np.vstack([pad, window]) if window.size else pad
        return window.copy()

    def read_seconds(self, seconds: float) -> Pcm:
        return self.read_latest(frames_for(seconds, self.sample_rate))
