from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import numpy as np

from ..config import AudioConfig
from . import Pcm, frames_for

# Blocks arrive every ``block_ms``, so this is far past any scheduling delay.
_STALL_AFTER_S = 5.0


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

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def read_latest(self, frames: int) -> Pcm:
        """The most recent ``frames``, channels last, oldest first."""
        ...

    def read_seconds(self, seconds: float) -> Pcm:
        return self.read_latest(frames_for(seconds, self.sample_rate))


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


def _open_input_stream(**settings: Any) -> Any:
    import sounddevice as sd

    return sd.InputStream(**settings)


def _resolve_device(name: str | None) -> int | None:
    if not name:
        return None
    import sounddevice as sd

    devices: list[Any] = list(sd.query_devices())
    matches = [
        index
        for index, info in enumerate(devices)
        if info["max_input_channels"] > 0 and name.lower() in info["name"].lower()
    ]
    if not matches:
        available = ", ".join(d["name"] for d in devices if d["max_input_channels"] > 0)
        raise ValueError(
            f"No input device matching {name!r}. Available inputs: {available}"
        )
    return matches[0]


class DeviceCapture(AudioSource):
    def __init__(
        self,
        config: AudioConfig,
        *,
        on_block: Callable[[Pcm], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        open_stream: Callable[..., Any] | None = None,
    ):
        self._config = config
        self._open_stream = open_stream or _open_input_stream
        # Read here rather than passed in, because the reading is taken on
        # PortAudio's own thread, where no caller supplies a ``now``.
        self._clock = clock
        self.sample_rate = config.sample_rate
        self.channels = config.channels
        capacity = frames_for(config.ring_s, config.sample_rate)
        self._ring = RingBuffer(capacity, config.channels)
        self._stream: Any = None
        self._on_block = on_block
        # Written on the callback thread and read on the loop. A single store
        # of an int or a float needs no lock.
        self._last_block_at: float | None = None
        self._dropped_blocks = 0

    def accept_block(self, pcm: Pcm, *, overflowed: bool = False) -> None:
        """Runs on PortAudio's own thread, so it must not block or log."""
        if overflowed:
            self._dropped_blocks += 1
        self._last_block_at = self._clock()
        self._ring.write(pcm)
        if self._on_block is not None:
            self._on_block(pcm)

    def _callback(self, indata: Pcm, frames: int, time_info: Any, status: Any) -> None:  # noqa: ARG002
        self.accept_block(indata, overflowed=bool(status))

    @property
    def dropped_blocks(self) -> int:
        return self._dropped_blocks

    @property
    def stalled(self) -> bool:
        last = self._last_block_at
        return last is not None and self._clock() - last > _STALL_AFTER_S

    def start(self) -> None:
        device = _resolve_device(self._config.device)
        self._stream = self._open_stream(
            device=device,
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="int16",
            blocksize=frames_for(self._config.block_ms / 1000, self.sample_rate),
            callback=self._callback,
        )
        # So a stream that never delivers a first block stalls like one that
        # stops delivering later.
        self._last_block_at = self._clock()
        self._stream.start()

    def stop(self) -> None:
        self._last_block_at = None
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def read_latest(self, frames: int) -> Pcm:
        return self._ring.read_latest(frames)
