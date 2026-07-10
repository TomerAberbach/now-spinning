"""audio subsystem."""

from __future__ import annotations


def frames_for(seconds: float, sample_rate: int) -> int:
    """Number of PCM frames spanning ``seconds`` at ``sample_rate``."""
    return int(seconds * sample_rate)
