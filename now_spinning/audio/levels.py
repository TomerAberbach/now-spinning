from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np
from numpy.typing import NDArray


def dbfs(amplitude: float) -> float:
    """A linear amplitude against int16 full scale, floored at the lowest level,
    which stands in for the negative infinity of a zero."""
    if amplitude <= 0:
        return LOWEST_LEVEL_DBFS
    return max(LOWEST_LEVEL_DBFS, 20.0 * float(np.log10(amplitude / FULL_SCALE)))


MUSIC_BAND_HZ = (300.0, 5000.0)
"""The low edge clears rumble and warp, the high edge the hiss and clicks of a silent
groove."""


def band_rms_dbfs(pcm: NDArray[Any], sample_rate: int) -> float:
    """Float input is taken as already scaled to full scale 1.0."""
    if pcm.size == 0:
        return LOWEST_LEVEL_DBFS

    samples = pcm.astype(np.float64)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if np.issubdtype(pcm.dtype, np.integer):
        samples = samples / FULL_SCALE
    if samples.size < 2:
        return LOWEST_LEVEL_DBFS

    window, selected, window_power = _spectrum_constants(samples.size, sample_rate)
    spectrum = np.abs(np.fft.rfft(samples * window)) ** 2

    # Parseval, divided by the window's power so the result compares with a
    # plain RMS.
    power = 2.0 * spectrum[selected].sum() / (samples.size * window_power)
    if power <= 0.0:
        return LOWEST_LEVEL_DBFS
    return max(LOWEST_LEVEL_DBFS, 10.0 * np.log10(power))


FULL_SCALE = 32768.0


@lru_cache(maxsize=8)
def _spectrum_constants(
    size: int, sample_rate: int
) -> tuple[NDArray[np.float64], NDArray[np.bool_], float]:
    """Cached, so the arrays are shared. Don't write to them."""
    window = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / sample_rate)
    low, high = MUSIC_BAND_HZ
    return window, (freqs >= low) & (freqs < high), float(np.dot(window, window))


LOWEST_LEVEL_DBFS = -120.0


@dataclass
class NoiseFloorTracker:
    max_quiet_dbfs: float
    floor_dbfs: float = LOWEST_LEVEL_DBFS
    attack: float = 0.5
    decay: float = 0.02
    """At ~10 blocks a second this converges within seconds, which a floor adopted with
    the turntable off needs to climb to its idle noise once it is on."""

    @property
    def adopted(self) -> bool:
        return self.floor_dbfs > LOWEST_LEVEL_DBFS

    def update(self, level_dbfs: float) -> float:
        if not self._adoptable(level_dbfs):
            return self.floor_dbfs
        if not self.adopted:
            self.floor_dbfs = level_dbfs
        elif level_dbfs < self.floor_dbfs:
            self.floor_dbfs += self.attack * (level_dbfs - self.floor_dbfs)
        else:
            self.floor_dbfs += self.decay * (level_dbfs - self.floor_dbfs)
        return self.floor_dbfs

    def lower(self, level_dbfs: float) -> float:
        """Like ``update``, but never rises: a quieter block proves the floor is
        at most that loud whatever is on the platter. With no floor adopted, it still
        adopts the first block, because no floor at all reads every quiet block
        as at the floor."""
        if self.adopted and level_dbfs >= self.floor_dbfs:
            return self.floor_dbfs
        return self.update(level_dbfs)

    def _adoptable(self, level_dbfs: float) -> bool:
        # Digital zeros come from a source not yet delivering, or one that
        # failed for a moment, and measure no noise. Adopting them would leave
        # the real floor to be approached at the decay rate.
        return LOWEST_LEVEL_DBFS < level_dbfs <= self.max_quiet_dbfs
