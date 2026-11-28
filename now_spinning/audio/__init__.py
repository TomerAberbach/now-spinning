from __future__ import annotations

from ..config import AudioConfig
from .device import DeviceAudioSource
from .recorder import Recorder
from .source import AudioSource
from .wav import WavAudioSource


def replay_source(path: str, *, loop: bool = False) -> tuple[AudioSource, Recorder]:
    """The WAV file, and a recorder that refuses every request."""
    return WavAudioSource(path, loop=loop), Recorder(None)


def live_source(config: AudioConfig) -> tuple[AudioSource, Recorder]:
    """The device, and the recorder its blocks pass through."""
    recorder = Recorder(config)
    return DeviceAudioSource(config, on_block=recorder.on_block), recorder
