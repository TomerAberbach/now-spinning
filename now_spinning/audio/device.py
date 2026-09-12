from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ..config import AudioConfig
from . import Pcm, frames_for
from .source import AudioSource, RingBuffer

# Blocks arrive every ``block_ms``, so this is far past any scheduling delay.
_STALL_AFTER_S = 5.0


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


class DeviceAudioSource(AudioSource):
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
