from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

Pcm = NDArray[np.int16]


def frames_for(seconds: float, sample_rate: int) -> int:
    return int(seconds * sample_rate)
