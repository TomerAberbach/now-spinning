from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto

from .. import journal
from ..audio.clips import Clip, build_clip
from ..audio.levels import LOWEST_LEVEL_DBFS, NoiseFloorTracker, band_rms_dbfs
from ..audio.pcm import Pcm, frames_for
from ..audio.source import AudioSource
from ..config import AudioConfig, TurntableConfig
from ..journal import entries


class LevelRange(Enum):
    """Where a block's level falls against the ``[turntable]`` bounds, which the
    config keeps ordered, so each block is in exactly one range."""

    QUIET = auto()
    """At or under max_quiet_dbfs."""
    GROOVE_NOISE = auto()
    """Over quiet, under max_groove_noise_dbfs."""
    FAINT_MUSIC = auto()
    """At or over max_groove_noise_dbfs, under min_music_dbfs."""
    MUSIC = auto()
    """At or over min_music_dbfs."""


class FloorAdoption(Enum):
    """What the noise floor may adopt from a quiet block."""

    NONE = auto()
    """Music may follow, so the quiet may be a gap's groove noise."""
    QUIETER = auto()
    """Only a block quieter than the floor. A needle may be resting in a lead-in
    groove, whose noise is as quiet as a lifted needle's by level alone."""
    ANY = auto()


@dataclass(frozen=True)
class Floor:
    dbfs: float
    margin_db: float


@dataclass(frozen=True)
class Classification:
    level_dbfs: float
    level_range: LevelRange
    floor: Floor | None = None
    """None until a floor has been adopted."""

    @property
    def music(self) -> bool:
        return self.level_range is LevelRange.MUSIC

    @property
    def audible(self) -> bool:
        return self.level_range in (LevelRange.FAINT_MUSIC, LevelRange.MUSIC)

    @property
    def floor_dbfs(self) -> float | None:
        return None if self.floor is None else self.floor.dbfs

    @property
    def off_the_floor(self) -> bool:
        return self.above_floor or not self.quiet

    @property
    def above_floor(self) -> bool:
        floor = self.floor
        return floor is not None and self.level_dbfs > floor.dbfs + floor.margin_db

    @property
    def quiet(self) -> bool:
        return self.level_range is LevelRange.QUIET

    @property
    def no_signal(self) -> bool:
        """The source delivered digital zeros, so the block measured nothing.
        Its level range is still quiet."""
        return self.level_dbfs <= LOWEST_LEVEL_DBFS


class AudioSignal(ABC):
    @abstractmethod
    def classify(self, now: float, *, adoption: FloorAdoption) -> Classification:
        """Measure and classify one block. ``adoption`` is what the noise
        floor may adopt from it."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> Clip:
        """Blocks for tens of milliseconds on a Pi."""
        ...

    @abstractmethod
    def flush(self) -> None: ...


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
        return stride, _COARSE_LEVELS_PER_ENTRY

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


class AudioSourceSignal(AudioSignal):
    def __init__(
        self,
        audio_config: AudioConfig,
        turntable_config: TurntableConfig,
        audio_source: AudioSource,
        *,
        level_trace: LevelTrace,
        measure: Callable[[Pcm, int], float] = band_rms_dbfs,
        noise_floor_dbfs: float | None = None,
    ):
        self._audio_config = audio_config
        self._turntable_config = turntable_config
        self._audio_source = audio_source
        self._level_trace = level_trace
        self._measure = measure
        self._dropped_blocks_reported = 0
        self._dropped_blocks_reported_at: float | None = None
        self._noise_floor_tracker = NoiseFloorTracker(
            max_quiet_dbfs=turntable_config.max_quiet_dbfs,
            floor_dbfs=LOWEST_LEVEL_DBFS
            if noise_floor_dbfs is None
            else noise_floor_dbfs,
        )

    def classify(self, now: float, *, adoption: FloorAdoption) -> Classification:
        self._report_dropped_blocks(now)
        block = self._audio_source.read_latest(
            frames_for(
                self._audio_config.block_ms / 1000, self._audio_source.sample_rate
            )
        )
        level = self._measure(block, self._audio_source.sample_rate)
        match adoption:
            case FloorAdoption.ANY:
                self._noise_floor_tracker.update(level)
            case FloorAdoption.QUIETER:
                self._noise_floor_tracker.lower(level)
            case FloorAdoption.NONE:
                pass
        classification = classify(level, self._floor_dbfs, self._turntable_config)
        self._level_trace.note(classification, now)
        return classification

    def _report_dropped_blocks(self, now: float) -> None:
        total = self._audio_source.dropped_blocks
        if total == self._dropped_blocks_reported:
            return
        reported_at = self._dropped_blocks_reported_at
        if (
            reported_at is not None
            and now - reported_at < _DROPPED_BLOCKS_REPORT_INTERVAL_S
        ):
            return
        journal.write(
            entries.AudioDroppedBlocks(
                total=total, since_last=total - self._dropped_blocks_reported
            )
        )
        self._dropped_blocks_reported = total
        self._dropped_blocks_reported_at = now

    def clip(self, seconds: float) -> Clip:
        return build_clip(self._audio_source, seconds=seconds)

    def flush(self) -> None:
        self._level_trace.flush(floor=self._floor_dbfs)

    @property
    def _floor_dbfs(self) -> float | None:
        return (
            self._noise_floor_tracker.floor_dbfs
            if self._noise_floor_tracker.adopted
            else None
        )


def classify(
    level_dbfs: float, floor_dbfs: float | None, turntable_config: TurntableConfig
) -> Classification:
    if level_dbfs >= turntable_config.min_music_dbfs:
        level_range = LevelRange.MUSIC
    elif level_dbfs >= turntable_config.max_groove_noise_dbfs:
        level_range = LevelRange.FAINT_MUSIC
    elif level_dbfs > turntable_config.max_quiet_dbfs:
        level_range = LevelRange.GROOVE_NOISE
    else:
        level_range = LevelRange.QUIET
    return Classification(
        level_dbfs=level_dbfs,
        level_range=level_range,
        floor=None
        if floor_dbfs is None
        else Floor(floor_dbfs, turntable_config.noise_floor_margin_db),
    )


_COARSE_LEVELS_PER_ENTRY = 60

_DROPPED_BLOCKS_REPORT_INTERVAL_S = 60.0
"""A failing interface drops blocks continuously, so the count is journaled at a cadence
rather than on each change."""


def coarsen_after_s(turntable_config: TurntableConfig) -> float:
    return _COARSEN_QUIET_MULTIPLE * max(
        turntable_config.min_idle_silence_s,
        turntable_config.max_gap_silence_s,
        turntable_config.min_run_out_silence_s,
    )


_COARSEN_QUIET_MULTIPLE = 2.0
"""Past the longest window any rule judges quiet over, so no stretch a rule is still
evaluating is traced coarsely."""
