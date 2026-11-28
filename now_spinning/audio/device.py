from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from types import TracebackType
from typing import Any, Self

from .. import journal
from ..config import AudioConfig
from ..journal import entries
from ..thread import to_thread
from .pcm import Pcm, frames_for
from .source import AudioSource, RingBuffer


class DeviceAudioSource(AudioSource):
    def __init__(
        self,
        audio_config: AudioConfig,
        *,
        on_block: Callable[[Pcm], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        open_stream: Callable[..., Any] | None = None,
    ):
        self._audio_config = audio_config
        self._open_stream = open_stream or _open_input_stream
        # Read here rather than passed in, because the reading is taken on
        # PortAudio's own thread, where no caller supplies a ``now``.
        self._clock = clock
        self.sample_rate = audio_config.sample_rate
        self.channels = audio_config.channels
        capacity = frames_for(audio_config.max_clip_s, audio_config.sample_rate)
        self._ring = RingBuffer(capacity, audio_config.channels)
        self._stream: Any = None
        self._on_block = on_block
        # Written on the callback thread and read on the loop. A single store
        # of an int or a float needs no lock.
        self._last_block_at: float | None = None
        self._dropped_blocks = 0

    @property
    def dropped_blocks(self) -> int:
        return self._dropped_blocks

    @property
    def stalled(self) -> bool:
        last_block_at = self._last_block_at
        return (
            last_block_at is not None and self._clock() - last_block_at > _STALL_AFTER_S
        )

    async def __aenter__(self) -> Self:
        # Opening the device blocks.
        await to_thread(self._open)
        return self

    def _open(self) -> None:
        device_index = _resolve_device(self._audio_config.device)
        self._stream = self._open_stream(
            device=device_index,
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="int16",
            blocksize=frames_for(self._audio_config.block_ms / 1000, self.sample_rate),
            callback=self._callback,
        )
        # So a stream that never delivers a first block stalls like one that
        # stops delivering later.
        self._last_block_at = self._clock()
        self._stream.start()

    def _callback(self, block: Pcm, frames: int, time_info: Any, status: Any) -> None:  # noqa: ARG002
        self.accept_block(block, overflowed=bool(status))

    def accept_block(self, block: Pcm, *, overflowed: bool = False) -> None:
        """Runs on PortAudio's own thread, so it must not block or log."""
        if overflowed:
            self._dropped_blocks += 1
        self._last_block_at = self._clock()
        self._ring.write(block)
        if self._on_block is not None:
            self._on_block(block)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            # A hung device never returns from closing, and the process must
            # still exit.
            await asyncio.wait_for(to_thread(self._close), _CLOSE_GRACE_S)
        except TimeoutError:
            journal.write(
                entries.OffloadTimedOut(task="audio.close", waited_s=_CLOSE_GRACE_S)
            )

    def _close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        # After the stream stops, because a callback still running would set
        # it again.
        self._last_block_at = None

    def read_latest(self, frames: int) -> Pcm:
        return self._ring.read_latest(frames)


def _open_input_stream(**settings: Any) -> Any:
    import sounddevice as sd

    return sd.InputStream(**settings)


_STALL_AFTER_S = 5.0
"""Blocks arrive every ``block_ms``, so this is far past any scheduling delay."""

_CLOSE_GRACE_S = 5.0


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
        available = ", ".join(
            info["name"] for info in devices if info["max_input_channels"] > 0
        )
        raise ValueError(
            f"No input device matching {name!r}. Available inputs: {available}"
        )
    return matches[0]
