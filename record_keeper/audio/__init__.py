"""audio subsystem."""

from __future__ import annotations


def frames_for(seconds: float, samplerate: int) -> int:
    """Number of PCM frames spanning ``seconds`` at ``samplerate``."""
    return int(seconds * samplerate)
