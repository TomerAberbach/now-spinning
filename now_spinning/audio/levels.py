from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray


def dbfs(amplitude: float) -> float:
    """A linear amplitude against int16 full scale, floored at the silence
    floor, which stands in for the negative infinity of a zero."""
    if amplitude <= 0:
        return SILENCE_FLOOR_DBFS
    return max(SILENCE_FLOOR_DBFS, 20.0 * float(np.log10(amplitude / FULL_SCALE)))


# The low edge clears rumble and warp, the high edge the hiss and clicks of a
# silent groove.
MUSIC_BAND_HZ = (300.0, 5000.0)


def band_rms_dbfs(
    pcm: NDArray[Any],
    sample_rate: int,
    band: tuple[float, float] = MUSIC_BAND_HZ,
) -> float:
    """Float input is taken as already scaled to full scale 1.0."""
    if pcm.size == 0:
        return SILENCE_FLOOR_DBFS

    samples = pcm.astype(np.float64)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if np.issubdtype(pcm.dtype, np.integer):
        samples = samples / FULL_SCALE
    if samples.size < 2:
        return SILENCE_FLOOR_DBFS

    window, selected, window_power = _spectrum_constants(
        samples.size, sample_rate, band
    )
    spectrum = np.abs(np.fft.rfft(samples * window)) ** 2

    # Parseval, divided by the window's power so the result compares with a
    # plain RMS.
    power = 2.0 * spectrum[selected].sum() / (samples.size * window_power)
    if power <= 0.0:
        return SILENCE_FLOOR_DBFS
    return max(SILENCE_FLOOR_DBFS, 10.0 * np.log10(power))


FULL_SCALE = 32768.0


@lru_cache(maxsize=8)
def _spectrum_constants(
    size: int, sample_rate: int, band: tuple[float, float]
) -> tuple[NDArray[np.float64], NDArray[np.bool_], float]:
    """Cached, so the arrays are shared. Don't write to them."""
    window = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / sample_rate)
    low, high = band
    return window, (freqs >= low) & (freqs < high), float(np.dot(window, window))


SILENCE_FLOOR_DBFS = -120.0


@dataclass
class NoiseFloorTracker:
    floor_dbfs: float = SILENCE_FLOOR_DBFS
    # Under the quietest playing measured (-60), so a soft passage misread as a
    # gap cannot raise the floor.
    max_quiet_dbfs: float = -65.0
    attack: float = 0.5
    # At ~10 blocks a second this converges within seconds, which a floor
    # learned with the turntable off needs to climb to its idle noise once it
    # is on.
    decay: float = 0.02

    _initialized: bool = False

    @classmethod
    def learned_at(cls, floor_dbfs: float, *, max_quiet_dbfs: float) -> Self:
        return cls(
            floor_dbfs=floor_dbfs, max_quiet_dbfs=max_quiet_dbfs, _initialized=True
        )

    @property
    def learned(self) -> bool:
        return self._initialized and self.floor_dbfs > SILENCE_FLOOR_DBFS

    def update(self, level_dbfs: float) -> float:
        if level_dbfs > self.max_quiet_dbfs:
            return self.floor_dbfs

        if not self._initialized:
            # A source not yet delivering reads as digital silence. Adopting
            # that as the floor would leave the real one to be approached at
            # the decay rate instead of adopted.
            if level_dbfs <= SILENCE_FLOOR_DBFS:
                return self.floor_dbfs
            self.floor_dbfs = level_dbfs
            self._initialized = True
        elif level_dbfs < self.floor_dbfs:
            self.floor_dbfs += self.attack * (level_dbfs - self.floor_dbfs)
        else:
            self.floor_dbfs += self.decay * (level_dbfs - self.floor_dbfs)
        return self.floor_dbfs
