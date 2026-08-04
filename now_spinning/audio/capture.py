"""Capture audio from the USB interface into a thread-safe ring buffer.

PortAudio delivers frames on its own high-priority callback thread. Each block
copies into a fixed-size ring buffer; the analysis loop reads from the other
end. The buffer is the boundary between the two threads, so a lock guards every
access; critical sections stay short (numpy slicing).
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import numpy as np

from ..config import AudioConfig
from . import Pcm, frames_for

# How long the device may go without delivering a block before the capture is
# declared dead. Blocks arrive every ``block_ms`` (100 ms by default), so this
# is orders of magnitude beyond any scheduling delay.
_STALL_AFTER_S = 5.0


class AudioStalledError(RuntimeError):
    """The capture device stopped delivering audio."""


class AudioSource(ABC):
    """Common interface for the live device and the file replay source.

    The three health readings are properties throughout, including where an
    implementation answers with a constant, because half of them are computed
    live and a reader must not have to know which half it was handed.
    """

    sample_rate: int
    channels: int

    @property
    @abstractmethod
    def finished(self) -> bool:
        """True once a finite source is exhausted (always False live)."""
        ...

    @property
    @abstractmethod
    def stalled(self) -> bool:
        """True once the source has stopped delivering audio."""
        ...

    @property
    @abstractmethod
    def dropped_blocks(self) -> int:
        """Blocks the source has reported dropping (always 0 offline)."""
        ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def read_latest(self, frames: int) -> Pcm:
        """Return the most recent ``frames`` samples (channels last)."""
        ...

    @abstractmethod
    def read_seconds(self, seconds: float) -> Pcm:
        """Return the most recent ``seconds`` of audio (channels last)."""
        ...


class RingBuffer:
    """A lock-guarded circular buffer of int16 PCM frames (channels last)."""

    def __init__(self, capacity_frames: int, channels: int):
        self._capacity = capacity_frames
        self._channels = channels
        self._buffer = np.zeros((capacity_frames, channels), dtype=np.int16)
        self._write = 0  # next write index
        self._filled = 0  # how many valid frames have been written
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
        """Return up to ``frames`` of the most recent audio in arrival order."""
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
    """Open a PortAudio input stream, importing sounddevice where it is used."""
    import sounddevice as sd

    return sd.InputStream(**settings)


class DeviceCapture(AudioSource):
    """Live capture from a ``sounddevice`` input stream into a ring buffer.

    A USB interface that re-enumerates, browns out, or has its stream aborted
    by PortAudio simply stops calling the callback. The ring keeps the last
    audio it received, so every read after that returns the same stale frames
    and playback looks like whatever the record was doing at the moment the
    device died. ``stalled`` is how a reader tells the difference.
    """

    def __init__(
        self,
        config: AudioConfig,
        *,
        on_block: Callable[[Pcm], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        open_stream: Callable[..., Any] | None = None,
    ):
        self._config = config
        # How the input stream is opened. A parameter because PortAudio is the
        # one thing here that needs hardware, so a caller with none of it can
        # still drive the whole lifecycle.
        self._open_stream = open_stream or _open_input_stream
        # How long since a block arrived is the one thing here that is timed,
        # and there is no caller to take a ``now`` from: the reading is taken
        # on PortAudio's own thread.
        self._clock = clock
        self.sample_rate = config.sample_rate
        self.channels = config.channels
        capacity = frames_for(config.ring_s, config.sample_rate)
        self._ring = RingBuffer(capacity, config.channels)
        self._stream: Any = None
        # Optional callback receiving every captured block. Runs on the
        # PortAudio callback thread, so it must be quick and non-blocking.
        self._on_block = on_block
        # Last block's arrival, and the count of over/underruns PortAudio has
        # reported. Both are written on the callback thread and read on the
        # analysis loop; single stores of an int/float need no lock.
        self._last_block_at: float | None = None
        self._dropped_blocks = 0

    @staticmethod
    def resolve_device(name: str | None) -> int | None:
        """Resolve a device-name substring to a PortAudio device index.

        Returns ``None`` (PortAudio default) when ``name`` is falsy. Raises
        ``ValueError`` with the available devices when no input matches.
        """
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
            available = ", ".join(
                d["name"] for d in devices if d["max_input_channels"] > 0
            )
            raise ValueError(
                f"No input device matching {name!r}. Available inputs: {available}"
            )
        return matches[0]

    def accept_block(self, pcm: Pcm, *, overflowed: bool = False) -> None:
        """Take one captured block into the ring.

        Runs on PortAudio's own thread, so it must be quick and non-blocking.
        """
        if overflowed:
            # Overflows/underruns are non-fatal, and the ring drops history.
            # Only counted here, because the callback thread must not touch
            # the log.
            self._dropped_blocks += 1
        self._last_block_at = self._clock()
        self._ring.write(pcm)
        if self._on_block is not None:
            self._on_block(pcm)

    def _callback(self, indata: Pcm, frames: int, time_info: Any, status: Any) -> None:  # noqa: ARG002
        """PortAudio's calling convention, onto :meth:`accept_block`."""
        self.accept_block(indata, overflowed=bool(status))

    @property
    def finished(self) -> bool:
        """A live device is never exhausted."""
        return False

    @property
    def dropped_blocks(self) -> int:
        return self._dropped_blocks

    @property
    def stalled(self) -> bool:
        """Whether the device has gone quiet as a *device*, not as a record."""
        last = self._last_block_at
        return last is not None and self._clock() - last > _STALL_AFTER_S

    def start(self) -> None:
        device = self.resolve_device(self._config.device)
        self._stream = self._open_stream(
            device=device,
            samplerate=self.sample_rate,  # sounddevice's own spelling
            channels=self.channels,
            dtype="int16",
            blocksize=frames_for(self._config.block_ms / 1000, self.sample_rate),
            callback=self._callback,
        )
        # Start the clock here, so a stream that never delivers its first block
        # stalls like one that stops delivering later.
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

    def read_seconds(self, seconds: float) -> Pcm:
        return self._ring.read_latest(frames_for(seconds, self.sample_rate))
