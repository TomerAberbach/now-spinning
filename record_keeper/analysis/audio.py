"""Layer 1: the signal, measured and classified.

Owns the audio source, the level measurement, the adaptive noise floor, the
per-frame classification every transition rule is written against, and the
level trace the journal contains. Nothing here is about turntables: it reports
whether a frame is loud enough to be music, quiet enough to be silence, and
whether the quiet contains surface noise above the floor.

The layer above drives this one a frame at a time through :meth:`Signal.observe`,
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
from ..audio.levels import NoiseFloorTracker, band_rms_dbfs
from ..audio.sampler import build_sample
from ..config import Config, TurntableConfig
from ..journal import records

# Levels per journaled record while the trace is coarse: one line a minute at
# the default stride, against one a second while a record plays.
_COARSE_LEVELS_PER_RECORD = 60

# How much longer than the longest window any playback rule judges quiet over
# the trace waits before coarsening. Quiet that has held this long is past
# every rule's window, so no region a rule is still evaluating is sampled
# coarsely. See :meth:`AudioSourceSignal._trace_shape`.
_COARSEN_QUIET_MULTIPLE = 2.0

# How often a growing dropped-block count is worth another journal record.
# PortAudio can only count over/underruns on its callback thread, and they are
# the signal a USB interface, cable or power supply is on its way out. A
# failing one drops blocks continuously, though, so the count is reported at a
# cadence rather than per block.
_OVERRUN_REPORT_INTERVAL_S = 60.0


@dataclass(frozen=True)
class Frame:
    """One analyzed frame, classified against the thresholds and noise floor."""

    music: bool  # loud enough to call music
    quiet: bool  # quiet enough to call silence
    above_floor: bool  # quiet but carrying surface noise above the floor
    musicish: bool  # louder than plausible groove noise: music or quiet playing
    # What the classification was made from, kept on the frame so that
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
) -> Frame:
    """Judge one measured level against the thresholds and the noise floor.

    A ``floor_dbfs`` of ``None`` means none has been learned yet, and surface
    noise cannot be distinguished from true silence: no quiet frame reads as
    above-floor, so quiet stretches resolve toward stopped and idle, where the
    floor is learned.
    """
    return Frame(
        music=level_dbfs >= config.music_threshold_dbfs,
        quiet=level_dbfs <= config.silence_threshold_dbfs,
        above_floor=floor_dbfs is not None
        and level_dbfs > floor_dbfs + config.noise_floor_margin_db,
        musicish=level_dbfs >= config.groove_noise_max_dbfs,
        level_dbfs=level_dbfs,
        floor_dbfs=floor_dbfs,
    )


class Signal(ABC):
    """This layer, as the layer above drives it.

    ``observe`` is what the machine above reads; the rest it only forwards —
    the clip identification is made from, and the lifecycle the stack is
    opened and closed by. Stated here rather than above, because an interface
    a layer implements belongs with the layer, and the two spellings of it
    were being kept in step by hand.
    """

    @abstractmethod
    def observe(self, now: float, *, learning: bool) -> Frame:
        """Measure one block and classify it."""
        ...

    @abstractmethod
    def clip(self, seconds: float) -> bytes:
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


class AudioSourceSignal(Signal):
    """The audio source, measured and classified frame by frame."""

    def __init__(
        self,
        config: Config,
        source: AudioSource,
        *,
        measure: Callable[[Pcm, int], float] = band_rms_dbfs,
    ):
        self._config = config
        self._source = source
        # How a block becomes a level. A parameter because the whole
        # fixture-replay mechanism is a recorded level trace standing in for
        # this one call, and it should not rest on a module attribute
        # staying patchable.
        self._measure = measure
        # The source's dropped-block count last journaled, and when.
        self._overruns_reported = 0
        self._overruns_reported_at = 0.0
        self._floor = NoiseFloorTracker(
            quiet_threshold_dbfs=config.turntable.silence_threshold_dbfs
        )
        # Levels accumulate into one journal record per second, because
        # per-block records would be most of the file's size for no added
        # fidelity.
        self._batch: list[float] = []
        # Blocks awaiting aggregation into one journaled level, and how many
        # of them go into each (one, except while the trace is coarse).
        self._group: list[float] = []
        self._stride = 1
        self._blocks_per_record = max(1, round(1000 / config.audio.block_ms))
        # How long the input has been continuously quiet, which is what the
        # trace's resolution turns on.
        self._quiet_since: float | None = None

    # -- driving --------------------------------------------------------------

    def observe(self, now: float, *, learning: bool) -> Frame:
        """Measure one block and classify it.

        ``learning`` is whether the noise floor should adopt this block: the
        floor is what the system sounds like with nothing playing, so it must
        not learn from music or from the gaps between tracks. The caller
        determines that, since only it has the playback state.
        """
        self._report_overruns(now)
        block = self._source.read_latest(
            frames_for(self._config.audio.block_ms / 1000, self._source.sample_rate)
        )
        level = self._measure(block, self._config.audio.sample_rate)
        if learning:
            self._floor.update(level)
        floor = self._floor.floor_dbfs if self._floor.learned else None
        self._trace(level, floor, now)
        return classify(level, floor, self._config.turntable)

    # -- forwarded to the source ----------------------------------------------

    def clip(self, seconds: float) -> bytes:
        """The last ``seconds`` of audio as a WAV, for identification.

        Blocking: a 301-tap convolution and a resample, tens of milliseconds
        on a Pi. The caller offloads it.
        """
        return build_sample(self._source, seconds=seconds)

    def start(self) -> None:
        self._source.start()

    def stop(self) -> None:
        self._source.stop()

    def _report_overruns(self, now: float) -> None:
        """Journal the source's dropped-block count while it keeps growing."""
        total = self._source.overruns
        if total == self._overruns_reported:
            return
        if now - self._overruns_reported_at < _OVERRUN_REPORT_INTERVAL_S:
            return
        journal.write(
            records.AudioOverruns(
                total=total, since_last=total - self._overruns_reported
            )
        )
        self._overruns_reported = total
        self._overruns_reported_at = now

    # -- the level trace ------------------------------------------------------

    def _trace(self, level: float, floor: float | None, now: float) -> None:
        """Accumulate the level trace, journaling one record per second.

        The floor is sampled at the batch's last block: it moves far slower
        than a block, and per-block copies would double the file.

        Long quiet is traced coarsely (see :meth:`_trace_shape`), so the record
        on the turntable is what a journal's size is spent on rather than the
        days of quiet either side of it.
        """
        if not self._config.journal.levels:
            return
        self._note_quiet(level, now)
        stride, per_record = self._trace_shape(now)
        if stride != self._stride:
            # The resolution changed: close the batch off at the old one
            # rather than write a record whose block_ms fits half of it.
            self._write_trace(floor)
            self._stride = stride
        self._group.append(level)
        if len(self._group) < stride:
            return
        # The loudest block of the group, not the mean: the trace exists to
        # show what crossed a threshold, and averaging buries a needle drop in
        # the silence around it.
        self._batch.append(round(max(self._group), 1))
        self._group.clear()
        if len(self._batch) >= per_record:
            self._write_trace(floor)

    def _note_quiet(self, level: float, now: float) -> None:
        if level <= self._config.turntable.silence_threshold_dbfs:
            if self._quiet_since is None:
                self._quiet_since = now
        else:
            self._quiet_since = None

    def _trace_shape(self, now: float) -> tuple[int, int]:
        """Blocks per journaled level, and levels per record.

        Playback is traced at full resolution, one record per second. A
        turntable spends its months quiet, and tracing that per block costs
        ~12 MB a day to record that the room was silent, so quiet that has
        held long enough collapses to one level per ``idle_level_s``.

        The rule is the duration of quiet, never the instantaneous level:
        inter-track gaps and run-out grooves are quiet too, and they are the
        stretches a journal is read for. Waiting out
        :data:`_COARSEN_QUIET_MULTIPLE` times the longest window any rule
        judges quiet over means a stretch a rule is still evaluating is never
        sampled coarsely. Signal that never goes quiet (a locked groove, a
        line input left connected to something else) keeps full resolution for
        as long as it lasts.
        """
        if self._quiet_since is None or now - self._quiet_since < self._coarsen_after():
            return 1, self._blocks_per_record
        stride = max(
            1,
            round(
                self._config.journal.idle_level_s * 1000 / self._config.audio.block_ms
            ),
        )
        return stride, _COARSE_LEVELS_PER_RECORD

    def _coarsen_after(self) -> float:
        cfg = self._config.turntable
        return _COARSEN_QUIET_MULTIPLE * max(
            cfg.idle_confirm_silence_s,
            cfg.gap_max_silence_s,
            cfg.run_out_min_silence_s,
        )

    def flush(self) -> None:
        """Write out whatever the trace has accumulated."""
        self._write_trace(None)

    def _write_trace(self, floor: float | None) -> None:
        """The same, with the floor the frame being traced was measured against.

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
        if floor is None and self._floor.learned:
            floor = self._floor.floor_dbfs
        journal.write(
            records.Levels(
                # The record's own resolution, so a reader needs nothing else
                # to lay its levels back on the run's time base.
                block_ms=self._config.audio.block_ms * self._stride,
                dbfs=tuple(self._batch),
                floor=None if floor is None else round(floor, 1),
            )
        )
        self._batch.clear()
