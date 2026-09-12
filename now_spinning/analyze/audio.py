from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from .. import journal
from ..audio import Pcm, frames_for
from ..audio.capture import AudioSource
from ..audio.clips import Clip, build_clip
from ..audio.levels import NoiseFloorTracker, band_rms_dbfs
from ..config import AudioConfig, TurntableConfig
from ..journal import entries

_COARSE_LEVELS_PER_RECORD = 60

# Past the longest window any rule judges quiet over, so no stretch a rule is
# still evaluating is traced coarsely.
_COARSEN_QUIET_MULTIPLE = 2.0

# A failing interface drops blocks continuously, so the count is journaled at a
# cadence rather than on each change.
_DROPPED_BLOCKS_REPORT_INTERVAL_S = 60.0


@dataclass(frozen=True)
class Classification:
    """``floor_dbfs`` is None until a floor has been learned, and ``above_floor``
    is False until then."""

    music: bool
    quiet: bool
    above_floor: bool
    musicish: bool
    level_dbfs: float
    floor_dbfs: float | None = None

    @property
    def noisy(self) -> bool:
        return self.above_floor or not self.quiet


def classify(
    level_dbfs: float, floor_dbfs: float | None, config: TurntableConfig
) -> Classification:
    return Classification(
        music=level_dbfs >= config.min_music_dbfs,
        quiet=level_dbfs <= config.max_quiet_dbfs,
        above_floor=floor_dbfs is not None
        and level_dbfs > floor_dbfs + config.noise_floor_margin_db,
        musicish=level_dbfs >= config.max_groove_noise_dbfs,
        level_dbfs=level_dbfs,
        floor_dbfs=floor_dbfs,
    )


class AudioSignal(ABC):
    @abstractmethod
    def observe(self, now: float, *, learning: bool) -> Classification:
        """Measure and classify one block. ``learning`` is whether the noise
        floor may adopt it."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> Clip:
        """Blocks for tens of milliseconds on a Pi."""
        ...

    @abstractmethod
    def flush(self) -> None: ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...


class AudioSourceSignal(AudioSignal):
    def __init__(
        self,
        audio: AudioConfig,
        turntable: TurntableConfig,
        source: AudioSource,
        *,
        trace: LevelTrace,
        measure: Callable[[Pcm, int], float] = band_rms_dbfs,
        noise_floor_dbfs: float | None = None,
    ):
        self._audio = audio
        self._turntable = turntable
        self._source = source
        self._trace = trace
        self._measure = measure
        self._dropped_blocks_reported = 0
        self._dropped_blocks_reported_at = 0.0
        max_quiet_dbfs = turntable.max_quiet_dbfs
        self._floor = (
            NoiseFloorTracker(max_quiet_dbfs=max_quiet_dbfs)
            if noise_floor_dbfs is None
            else NoiseFloorTracker.learned_at(
                noise_floor_dbfs, max_quiet_dbfs=max_quiet_dbfs
            )
        )

    def observe(self, now: float, *, learning: bool) -> Classification:
        self._report_dropped_blocks(now)
        block = self._source.read_latest(
            frames_for(self._audio.block_ms / 1000, self._source.sample_rate)
        )
        level = self._measure(block, self._source.sample_rate)
        if learning:
            self._floor.update(level)
        classification = classify(level, self._floor_dbfs, self._turntable)
        self._trace.note(classification, now)
        return classification

    def _report_dropped_blocks(self, now: float) -> None:
        total = self._source.dropped_blocks
        if total == self._dropped_blocks_reported:
            return
        if now - self._dropped_blocks_reported_at < _DROPPED_BLOCKS_REPORT_INTERVAL_S:
            return
        journal.write(
            entries.AudioDroppedBlocks(
                total=total, since_last=total - self._dropped_blocks_reported
            )
        )
        self._dropped_blocks_reported = total
        self._dropped_blocks_reported_at = now

    @property
    def _floor_dbfs(self) -> float | None:
        return self._floor.floor_dbfs if self._floor.learned else None

    def clip(self, seconds: float) -> Clip:
        return build_clip(self._source, seconds=seconds)

    def start(self) -> None:
        self._source.start()

    def stop(self) -> None:
        self._source.stop()

    def flush(self) -> None:
        self._trace.flush(floor=self._floor_dbfs)


def coarsen_after_s(turntable: TurntableConfig) -> float:
    return _COARSEN_QUIET_MULTIPLE * max(
        turntable.min_idle_silence_s,
        turntable.max_gap_silence_s,
        turntable.min_run_out_silence_s,
    )


class LevelTrace:
    def __init__(
        self,
        *,
        levels: bool,
        block_ms: int,
        idle_period_s: float,
        coarsen_after_s: float,
    ):
        self._levels = levels
        self._block_ms = block_ms
        self._idle_period_s = idle_period_s
        self._coarsen_after_s = coarsen_after_s
        self._batch: list[float] = []
        self._group: list[float] = []
        self._stride = 1
        self._blocks_per_entry = max(1, round(1000 / block_ms))
        self._quiet_since: float | None = None

    def note(self, classification: Classification, now: float) -> None:
        if not self._levels:
            return
        level, floor = classification.level_dbfs, classification.floor_dbfs
        if not classification.quiet:
            self._quiet_since = None
        elif self._quiet_since is None:
            self._quiet_since = now
        stride, per_entry = self._shape(now)
        if stride != self._stride:
            # Written at the old stride, or one entry's block_ms fits half of it.
            self._write(floor)
            self._stride = stride
        self._group.append(level)
        if len(self._group) < stride:
            return
        self._batch.append(round(max(self._group), 1))
        self._group.clear()
        if len(self._batch) >= per_entry:
            # The last block's floor stands for the batch: the floor moves far
            # slower than a block.
            self._write(floor)

    def _shape(self, now: float) -> tuple[int, int]:
        """Blocks per journaled level, and levels per entry."""
        if self._quiet_since is None or now - self._quiet_since < self._coarsen_after_s:
            return 1, self._blocks_per_entry
        stride = max(1, round(self._idle_period_s * 1000 / self._block_ms))
        return stride, _COARSE_LEVELS_PER_RECORD

    def flush(self, *, floor: float | None = None) -> None:
        self._write(floor)

    def _write(self, floor: float | None) -> None:
        if self._group:
            self._batch.append(round(max(self._group), 1))
            self._group.clear()
        if not self._batch:
            return
        journal.write(
            entries.Levels(
                block_ms=self._block_ms * self._stride,
                dbfs=tuple(self._batch),
                floor=None if floor is None else round(floor, 1),
            )
        )
        self._batch.clear()
