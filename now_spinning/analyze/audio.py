"""Layer 1: the signal, measured and classified.

Owns the audio source, the level measurement, the adaptive noise floor, the
per-block classification every transition rule is written against, and the
level trace the journal contains. Nothing here is about turntables: it reports
whether a classification is loud enough to be music, quiet enough to be silence, and
whether the quiet contains surface noise above the floor.

The layer above drives this one a block at a time through :meth:`AudioSignal.observe`,
which is deliberately a single call. Measuring, learning the floor and
classifying against it happen in one fixed order, where the floor folds in the
current level before that level is compared against it, and an ordering that
lived across two calls would be a convention rather than a guarantee.
"""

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

# Levels per journaled entry while the trace is coarse: one line a minute at
# the default stride, against one a second while a record plays.
_COARSE_LEVELS_PER_RECORD = 60

# How much longer than the longest window any playback rule judges quiet over
# the trace waits before coarsening. Quiet that has held this long is past
# every rule's window, so no region a rule is still evaluating is sampled
# coarsely. See :meth:`AudioSourceSignal._trace_shape`.
_COARSEN_QUIET_MULTIPLE = 2.0

# How often a growing dropped-block count is worth another journal entry.
# PortAudio can only count over/underruns on its callback thread, and they are
# the signal a USB interface, cable or power supply is on its way out. A
# failing one drops blocks continuously, though, so the count is reported at a
# cadence rather than per block.
_OVERRUN_REPORT_INTERVAL_S = 60.0


@dataclass(frozen=True)
class Classification:
    """One block's verdicts against the thresholds and noise floor."""

    music: bool  # loud enough to call music
    quiet: bool  # quiet enough to call silence
    above_floor: bool  # quiet but carrying surface noise above the floor
    musicish: bool  # louder than plausible groove noise: music or quiet playing
    # What the classification was made from, kept on the classification so that
    # whatever acts on it can record what it acted on. ``floor_dbfs`` is None
    # until a floor has been learned.
    level_dbfs: float
    floor_dbfs: float | None = None

    @property
    def noisy(self) -> bool:
        """Anything but true silence at the floor: music, deadband, crackle."""
        return self.music or self.above_floor or not self.quiet


def classify(
    level_dbfs: float, floor_dbfs: float | None, config: TurntableConfig
) -> Classification:
    """Judge one measured level against the thresholds and the noise floor.

    A ``floor_dbfs`` of ``None`` means none has been learned yet, and surface
    noise cannot be distinguished from true silence: no quiet block reads as
    above-floor, so quiet stretches resolve toward stopped and idle, where the
    floor is learned.
    """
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
    """This layer, as the layer above drives it.

    ``observe`` is what the machine above reads; the rest it only forwards —
    the clip identification is made from, and the lifecycle the stack is
    opened and closed by. Stated here rather than above, because an interface
    a layer implements belongs with the layer, and the two spellings of it
    were being kept in step by hand.
    """

    @abstractmethod
    def observe(self, now: float, *, learning: bool) -> Classification:
        """Measure one block and classify it."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> Clip:
        """The last ``seconds`` of audio as a WAV, for identification."""
        ...

    @abstractmethod
    def flush(self) -> None:
        """Write out whatever the trace has accumulated."""
        ...

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...


class AudioSourceSignal(AudioSignal):
    """The audio source, measured and classified block by block."""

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
        # What of the levels reaches the journal, and at what resolution:
        # journal policy, built where the journal's settings are read and
        # handed in like ``measure``.
        self._trace = trace
        # How a block becomes a level. A parameter because the whole
        # example-replay mechanism is a recorded level trace standing in for
        # this one call, and it should not rest on a module attribute
        # staying patchable.
        self._measure = measure
        # The source's dropped-block count last journaled, and when.
        self._dropped_blocks_reported = 0
        self._dropped_blocks_reported_at = 0.0
        # A floor to start from, for a caller replaying a trace that opens
        # after the quiet the floor was learned over.
        max_quiet_dbfs = turntable.max_quiet_dbfs
        self._floor = (
            NoiseFloorTracker(max_quiet_dbfs=max_quiet_dbfs)
            if noise_floor_dbfs is None
            else NoiseFloorTracker.learned_at(
                noise_floor_dbfs, max_quiet_dbfs=max_quiet_dbfs
            )
        )

    # -- driving --------------------------------------------------------------

    def observe(self, now: float, *, learning: bool) -> Classification:
        """Measure one block and classify it.

        ``learning`` is whether the noise floor should adopt this block: the
        floor is what the system sounds like with nothing playing, so it must
        not learn from music or from the gaps between tracks. The caller
        determines that, since only it has the playback state.
        """
        self._report_dropped_blocks(now)
        block = self._source.read_latest(
            frames_for(self._audio.block_ms / 1000, self._source.sample_rate)
        )
        level = self._measure(block, self._audio.sample_rate)
        if learning:
            self._floor.update(level)
        floor = self._floor.floor_dbfs if self._floor.learned else None
        self._trace.note(level, floor, now)
        return classify(level, floor, self._turntable)

    # -- forwarded to the source ----------------------------------------------

    def clip(self, seconds: float) -> Clip:
        """The last ``seconds`` of audio as a WAV, for identification.

        Blocking: a 301-tap convolution and a resample, tens of milliseconds
        on a Pi. The caller offloads it.
        """
        return build_clip(self._source, seconds=seconds)

    def start(self) -> None:
        self._source.start()

    def stop(self) -> None:
        self._source.stop()

    def _report_dropped_blocks(self, now: float) -> None:
        """Journal the source's dropped-block count while it keeps growing."""
        total = self._source.dropped_blocks
        if total == self._dropped_blocks_reported:
            return
        if now - self._dropped_blocks_reported_at < _OVERRUN_REPORT_INTERVAL_S:
            return
        journal.write(
            entries.AudioDroppedBlocks(
                total=total, since_last=total - self._dropped_blocks_reported
            )
        )
        self._dropped_blocks_reported = total
        self._dropped_blocks_reported_at = now

    def flush(self) -> None:
        """Write out whatever the trace has accumulated."""
        self._trace.flush(floor=self._floor.floor_dbfs if self._floor.learned else None)


def coarsen_after_s(turntable: TurntableConfig) -> float:
    """How long quiet must hold before the trace collapses to one level per
    ``idle_level_period_s``.

    :data:`_COARSEN_QUIET_MULTIPLE` times the longest window any rule judges
    quiet over, so a stretch a rule is still evaluating is never sampled
    coarsely. Anything reading a trace has to lay each entry out at its own
    stride, so what decides that stride is part of what the trace is.
    """
    return _COARSEN_QUIET_MULTIPLE * max(
        turntable.min_idle_silence_s,
        turntable.max_gap_silence_s,
        turntable.min_run_out_silence_s,
    )


class LevelTrace:
    """The level trace: what of the levels reaches the journal, and how finely.

    Levels accumulate into one journal entry per second, because per-block
    entries would be most of the file's size for no added fidelity. Long
    quiet is traced coarsely (see :meth:`_shape`), so the record on the
    turntable is what a journal's size is spent on rather than the days of
    quiet either side of it.

    ``levels`` off traces nothing. ``idle_period_s`` is how much quiet each
    journaled level covers once quiet has held for ``coarsen_after_s``, and
    ``max_quiet_dbfs`` is the level at or below which a block counts as
    quiet.
    """

    def __init__(
        self,
        *,
        levels: bool,
        block_ms: int,
        idle_period_s: float,
        coarsen_after_s: float,
        max_quiet_dbfs: float,
    ):
        self._levels = levels
        self._block_ms = block_ms
        self._idle_period_s = idle_period_s
        self.coarsen_after_s = coarsen_after_s
        self._max_quiet_dbfs = max_quiet_dbfs
        self._batch: list[float] = []
        # Blocks awaiting aggregation into one journaled level, and how many
        # of them go into each (one, except while the trace is coarse).
        self._group: list[float] = []
        self._stride = 1
        self._blocks_per_entry = max(1, round(1000 / block_ms))
        # How long the input has been continuously quiet, which is what the
        # trace's resolution turns on.
        self._quiet_since: float | None = None

    def note(self, level: float, floor: float | None, now: float) -> None:
        """Take one block's level, journaling an entry once enough are in.

        The floor is sampled at the batch's last block: it moves far slower
        than a block, and per-block copies would double the file.
        """
        if not self._levels:
            return
        self._note_quiet(level, now)
        stride, per_entry = self._shape(now)
        if stride != self._stride:
            # The resolution changed: close the batch off at the old one
            # rather than write an entry whose block_ms fits half of it.
            self._write(floor)
            self._stride = stride
        self._group.append(level)
        if len(self._group) < stride:
            return
        # The loudest block of the group, not the mean: the trace exists to
        # show what crossed a threshold, and averaging buries a needle drop in
        # the silence around it.
        self._batch.append(round(max(self._group), 1))
        self._group.clear()
        if len(self._batch) >= per_entry:
            self._write(floor)

    def _note_quiet(self, level: float, now: float) -> None:
        if level <= self._max_quiet_dbfs:
            if self._quiet_since is None:
                self._quiet_since = now
        else:
            self._quiet_since = None

    def _shape(self, now: float) -> tuple[int, int]:
        """Blocks per journaled level, and levels per entry.

        Playback is traced at full resolution, one entry per second. A
        turntable spends its months quiet, and tracing that per block costs
        ~12 MB a day to record that the room was silent, so quiet that has
        held long enough collapses to one level per ``idle_period_s``.

        The rule is the duration of quiet, never the instantaneous level:
        inter-track gaps and run-out grooves are quiet too, and they are the
        stretches a journal is read for. A signal that never goes quiet (a
        locked groove, a line input left connected to something else) keeps
        full resolution for as long as it lasts.
        """
        if self._quiet_since is None or now - self._quiet_since < self.coarsen_after_s:
            return 1, self._blocks_per_entry
        stride = max(1, round(self._idle_period_s * 1000 / self._block_ms))
        return stride, _COARSE_LEVELS_PER_RECORD

    def flush(self, *, floor: float | None = None) -> None:
        """Write out whatever has accumulated, against ``floor`` if known."""
        self._write(floor)

    def _write(self, floor: float | None) -> None:
        """The same, with the floor the level being traced was measured against.

        Separate from :meth:`flush` because ``floor`` is a reading the tracing
        already has in hand and a caller from outside has no business
        supplying — one name with two faces, and the outward one is the
        narrower.
        """
        if self._group:
            self._batch.append(round(max(self._group), 1))
            self._group.clear()
        if not self._batch:
            return
        journal.write(
            entries.Levels(
                # The record's own resolution, so a reader needs nothing else
                # to lay its levels back on the process's time base.
                block_ms=self._block_ms * self._stride,
                dbfs=tuple(self._batch),
                floor=None if floor is None else round(floor, 1),
            )
        )
        self._batch.clear()
