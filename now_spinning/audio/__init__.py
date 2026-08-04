"""audio subsystem."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

# PCM as it moves through the program: int16 samples, channels last.
Pcm = NDArray[np.int16]


def frames_for(seconds: float, sample_rate: int) -> int:
    """Number of PCM frames spanning ``seconds`` at ``sample_rate``."""
    return int(seconds * sample_rate)
