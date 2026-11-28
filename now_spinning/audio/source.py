from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from types import TracebackType
from typing import Self

import numpy as np

from .pcm import Pcm, frames_for


class AudioStalledError(RuntimeError): ...


class AudioSource(ABC):
    sample_rate: int
    channels: int

    @property
    def finished(self) -> bool:
        return False

    @property
    def stalled(self) -> bool:
        return False

    @property
    def dropped_blocks(self) -> int:
        return 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        return None

    def read_seconds(self, seconds: float) -> Pcm:
        return self.read_latest(frames_for(seconds, self.sample_rate))

    @abstractmethod
    def read_latest(self, frames: int) -> Pcm:
        """The most recent ``frames``, channels last, oldest first."""
        ...


class RingBuffer:
    def __init__(self, capacity_frames: int, channels: int):
        self._capacity = capacity_frames
        self._channels = channels
        self._buffer = np.zeros((capacity_frames, channels), dtype=np.int16)
        self._write = 0
        self._filled = 0
        self._lock = threading.Lock()

    def write(self, block: Pcm) -> None:
        block = np.asarray(block, dtype=np.int16)
        if block.ndim == 1:
            block = block.reshape(-1, 1)
        n = block.shape[0]
        if n == 0:
            return
        if n >= self._capacity:
            block = block[-self._capacity :]
            n = block.shape[0]

        with self._lock:
            end = self._write + n
            if end <= self._capacity:
                self._buffer[self._write : end] = block
            else:
                first = self._capacity - self._write
                self._buffer[self._write :] = block[:first]
                self._buffer[: end - self._capacity] = block[first:]
            self._write = end % self._capacity
            self._filled = min(self._capacity, self._filled + n)

    def read_latest(self, frames: int) -> Pcm:
        """Up to ``frames``: fewer while the ring is still filling."""
        with self._lock:
            n = min(frames, self._filled)
            if n == 0:
                return np.zeros((0, self._channels), dtype=np.int16)
            start = (self._write - n) % self._capacity
            end = start + n
            if end <= self._capacity:
                return self._buffer[start:end].copy()
            first = self._capacity - start
            out = np.empty((n, self._channels), dtype=np.int16)
            out[:first] = self._buffer[start:]
            out[first:] = self._buffer[: n - first]
            return out
