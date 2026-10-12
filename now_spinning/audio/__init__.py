from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from ..config import AudioConfig
    from .recorder import Recorder
    from .source import AudioSource

Pcm = NDArray[np.int16]


def frames_for(seconds: float, sample_rate: int) -> int:
    return int(seconds * sample_rate)


def replay_source(path: str, *, loop: bool = False) -> tuple[AudioSource, Recorder]:
    """The WAV file, and a recorder that refuses every request."""
    from .recorder import Recorder
    from .wav import WavAudioSource

    return WavAudioSource(path, loop=loop), Recorder(None)


def live_source(config: AudioConfig) -> tuple[AudioSource, Recorder]:
    """The device, and the recorder its blocks pass through. The hardware
    imports stay inside, so a replay loads no PortAudio."""
    from .device import DeviceAudioSource
    from .recorder import Recorder

    recorder = Recorder(config)
    return DeviceAudioSource(config, on_block=recorder.on_block), recorder
