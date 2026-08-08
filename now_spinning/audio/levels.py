"""Per-frame level measurement and adaptive noise-floor tracking.

The state machine tells three things apart: true silence (idle), faint surface
noise / run-out groove, and music. Absolute thresholds separate music from
quiet, but whether quiet is truly silent or just a run-out groove depends on the
record and system, so the noise floor is learned adaptively.

Level is measured over the band music occupies, not broadband. Below that band
sit turntable rumble and record warp, which carry no indication that music is
playing yet are often the loudest thing on the platter: measured across four
records, a run-out groove reads within a few dB of the music broadband while
sitting 25-30 dB below it in-band. Broadband, then, a quiet passage and a gap
are indistinguishable; in-band, every record's gaps and run-out land on the
same groove floor near -83 dBFS while even pianissimo playing stays above -60.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray

# Full-scale reference for 16-bit signed PCM.
_FULL_SCALE = 32768.0
# dBFS reported for a buffer with no energy (avoids -inf).
SILENCE_FLOOR_DBFS = -120.0

# The band the level is measured over. The low edge clears rumble and warp
# (both concentrated below ~100 Hz) with margin; the high edge clears the
# surface hiss and click energy that dominates a silent groove, while keeping
# the range where orchestral and vocal fundamentals actually live.
MUSIC_BAND_HZ = (300.0, 5000.0)


def rms_dbfs(frame: NDArray[Any]) -> float:
    """Return the RMS level of a PCM frame in dBFS.

    Accepts mono or multi-channel int16/float arrays. Multi-channel input is
    flattened so the measurement reflects total energy.
    """
    if frame.size == 0:
        return SILENCE_FLOOR_DBFS

    samples = frame.reshape(-1).astype(np.float64)
    # Sum of squares in one pass (no per-frame square/mean temporaries).
    rms = np.sqrt(float(np.dot(samples, samples)) / samples.size)
    # Normalize int PCM to [-1, 1]; float input assumed already normalized.
    if np.issubdtype(frame.dtype, np.integer):
        rms /= _FULL_SCALE
    if rms <= 0.0:
        return SILENCE_FLOOR_DBFS
    return max(SILENCE_FLOOR_DBFS, 20.0 * np.log10(rms))


@lru_cache(maxsize=8)
def _spectrum_constants(
    size: int, sample_rate: int, band: tuple[float, float]
) -> tuple[NDArray[np.float64], NDArray[np.bool_], float]:
    """The window, band mask, and window power for a given frame length.

    None of the three depends on the audio, and the analysis loop measures the
    same handful of frame lengths for as long as the program runs — so they are
    built once each rather than ten times a second forever. The arrays are
    shared with every caller and must not be written to.
    """
    window = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / sample_rate)
    low, high = band
    return window, (freqs >= low) & (freqs < high), float(np.dot(window, window))


def band_rms_dbfs(
    frame: NDArray[Any],
    sample_rate: int,
    band: tuple[float, float] = MUSIC_BAND_HZ,
) -> float:
    """Return a frame's RMS level in dBFS, restricted to ``band``.

    Accepts mono or multi-channel int16/float arrays; channels are averaged so
    a mostly-mono groove doesn't read twice its level.

    Measured by summing power over the band's spectrum rather than filtering
    in the time domain: a filter would have to carry state between frames to
    avoid edge transients, and the transform is the cheaper of the two here.
    """
    if frame.size == 0:
        return SILENCE_FLOOR_DBFS

    samples = frame.astype(np.float64)
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if np.issubdtype(frame.dtype, np.integer):
        samples = samples / _FULL_SCALE
    if samples.size < 2:
        return SILENCE_FLOOR_DBFS

    # Taper the frame so a partial cycle at either edge doesn't smear energy
    # across the whole spectrum and swamp a quiet band.
    window, selected, window_power = _spectrum_constants(
        samples.size, sample_rate, band
    )
    spectrum = np.abs(np.fft.rfft(samples * window)) ** 2

    # Parseval, with the window's power removed so the result is the band's
    # share of mean square and stays comparable to a plain RMS.
    power = 2.0 * spectrum[selected].sum() / (samples.size * window_power)
    if power <= 0.0:
        return SILENCE_FLOOR_DBFS
    return max(SILENCE_FLOOR_DBFS, 10.0 * np.log10(power))


@dataclass
class NoiseFloorTracker:
    """Tracks the quietest *sustained* level seen: the true noise floor.

    Drops toward new minima quickly (so a quiet record is recognized) and rises
    only slowly (so one loud transient does not inflate the floor). Only quiet
    frames update it, so music never drags the estimate up.
    """

    floor_dbfs: float = SILENCE_FLOOR_DBFS
    # Only learn from frames below this. Sits under the quietest playing so a
    # soft passage misread as a gap can't drag the floor up toward the music.
    max_quiet_dbfs: float = -65.0
    attack: float = 0.5  # weight toward a newly-seen lower level
    # Weight toward rising back up. Must converge within seconds at ~10 fps:
    # a floor seeded during turntable-off silence must climb to the turntable-on
    # idle noise, or that idle noise reads as "surface noise" forever. The caller
    # gates updates to states where nothing is playing.
    decay: float = 0.02

    _initialized: bool = False

    @classmethod
    def learned_at(cls, floor_dbfs: float, *, max_quiet_dbfs: float) -> Self:
        """A tracker carrying a floor something else already measured.

        A process learns its floor over the idle before a record goes on. An
        example's level trace begins at the needle drop, because a journal
        does, so a replay of one has no idle to learn from and would read
        every groove-quiet gap of the first side as true silence.
        """
        return cls(
            floor_dbfs=floor_dbfs, max_quiet_dbfs=max_quiet_dbfs, _initialized=True
        )

    @property
    def learned(self) -> bool:
        """Whether a real floor has been observed.

        False until a quiet frame has been fed, and while the estimate still
        sits at the silence sentinel (a digitally dead input, not a measured
        floor). An unlearned floor cannot separate surface noise from true
        silence and should not be used for that comparison.
        """
        return self._initialized and self.floor_dbfs > SILENCE_FLOOR_DBFS

    def update(self, level_dbfs: float) -> float:
        """Feed one frame's level; return the current floor estimate."""
        if level_dbfs > self.max_quiet_dbfs:
            # Music / loud surface noise: don't let it raise the floor.
            return self.floor_dbfs

        if not self._initialized:
            self.floor_dbfs = level_dbfs
            self._initialized = True
        elif level_dbfs < self.floor_dbfs:
            self.floor_dbfs += self.attack * (level_dbfs - self.floor_dbfs)
        else:
            self.floor_dbfs += self.decay * (level_dbfs - self.floor_dbfs)
        return self.floor_dbfs
