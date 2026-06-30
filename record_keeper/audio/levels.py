"""Per-frame level measurement and adaptive noise-floor tracking.

The state machine needs to tell three things apart: true silence (idle), faint
surface noise / run-out groove, and music. Absolute thresholds handle music vs.
quiet, but "is this quiet *truly* silent or just a run-out groove?" depends on
the record and system, so we learn the noise floor adaptively.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Full-scale reference for 16-bit signed PCM.
_FULL_SCALE = 32768.0
# dBFS reported for a buffer with no energy (avoids -inf).
SILENCE_FLOOR_DBFS = -120.0


def rms_dbfs(frame: np.ndarray) -> float:
    """Return the RMS level of a PCM frame in dBFS.

    Accepts mono or multi-channel int16/float arrays. Multi-channel input is
    flattened so the measurement reflects total energy.
    """
    if frame.size == 0:
        return SILENCE_FLOOR_DBFS

    samples = frame.reshape(-1).astype(np.float64)
    # Sum of squares in one pass (no per-frame square/mean temporaries).
    rms = np.sqrt(float(np.dot(samples, samples)) / samples.size)
    # Normalise int PCM to [-1, 1]; float input assumed already normalised.
    if np.issubdtype(frame.dtype, np.integer):
        rms /= _FULL_SCALE
    if rms <= 0.0:
        return SILENCE_FLOOR_DBFS
    return max(SILENCE_FLOOR_DBFS, 20.0 * np.log10(rms))


@dataclass
class NoiseFloorTracker:
    """Tracks the quietest *sustained* level seen: the true noise floor.

    Drops toward new minima quickly (so a quiet record is recognised) and rises
    only slowly (so one loud transient does not inflate the floor). Only quiet
    frames update it, so music never drags the estimate up.
    """

    floor_dbfs: float = SILENCE_FLOOR_DBFS
    quiet_threshold_dbfs: float = -45.0  # only learn from frames below this
    attack: float = 0.5  # weight toward a newly-seen lower level
    decay: float = 0.001  # weight toward rising back up

    _initialised: bool = False

    def update(self, level_dbfs: float) -> float:
        """Feed one frame's level; return the current floor estimate."""
        if level_dbfs > self.quiet_threshold_dbfs:
            # Music / loud surface noise: don't let it raise the floor.
            return self.floor_dbfs

        if not self._initialised:
            self.floor_dbfs = level_dbfs
            self._initialised = True
        elif level_dbfs < self.floor_dbfs:
            self.floor_dbfs += self.attack * (level_dbfs - self.floor_dbfs)
        else:
            self.floor_dbfs += self.decay * (level_dbfs - self.floor_dbfs)
        return self.floor_dbfs
