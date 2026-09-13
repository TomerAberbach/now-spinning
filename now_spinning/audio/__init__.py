from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from ..config import AudioConfig
    from .source import AudioSource
    from .wav import WavWriter

Pcm = NDArray[np.int16]


def frames_for(seconds: float, sample_rate: int) -> int:
    return int(seconds * sample_rate)


def replay_source(path: str, *, loop: bool = False) -> AudioSource:
    from .wav import WavAudioSource

    return WavAudioSource(path, loop=loop)


def live_source(
    config: AudioConfig, *, wav_path: str | None = None
) -> tuple[AudioSource, WavWriter | None]:
    """The device, and the writer saving its blocks where a WAV path is given.
    The hardware imports stay inside, so a replay loads no PortAudio."""
    from .device import DeviceAudioSource

    if wav_path is None:
        return DeviceAudioSource(config), None
    from .wav import WavWriter

    wav_writer = WavWriter(wav_path, config.sample_rate, config.channels)
    return DeviceAudioSource(config, on_block=wav_writer.on_block), wav_writer
