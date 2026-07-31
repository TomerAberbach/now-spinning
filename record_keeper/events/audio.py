"""Layer 1: what the signal sounds like.

Owns the audio source, the level measurement, the adaptive noise floor, the
per-frame classification every transition rule is written against, and the
level trace the journal carries. Nothing here knows what a turntable is: it
reports whether a frame is loud enough to be music, quiet enough to be
silence, and whether the quiet carries surface noise above the floor.

The layer above drives this one a frame at a time through :meth:`Signal.observe`,
which is deliberately a single call. Measuring, learning the floor and
classifying against it happen in one fixed order — the floor folds in the
current level *before* that level is compared against it — and an ordering
that lived across two calls would be a convention rather than a guarantee.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from .. import journal
from ..audio import frames_for
from ..audio.capture import AudioSource
from ..audio.levels import SILENCE_FLOOR_DBFS, NoiseFloorTracker, band_rms_dbfs
from ..audio.sampler import build_sample
from ..config import Config, StateConfig
from ..journal import records

# Levels per journaled record while the trace is coarse: one line a minute at
# the default stride, against one a second while a record plays.
_COARSE_LEVELS_PER_RECORD = 60

# How much longer than the longest window any playback rule judges quiet over
# the trace waits before coarsening. Quiet that has held this long cannot
# still be under deliberation, so no region a rule is reasoning about is ever
# sampled coarsely. See :meth:`Signal._trace_shape`.
_COARSEN_QUIET_MULTIPLE = 2.0


@dataclass(frozen=True)
class Frame:
    """One analyzed frame, classified against the thresholds and noise floor."""

    music: bool  # loud enough to call music
    quiet: bool  # quiet enough to call silence
    above_floor: bool  # quiet but carrying surface noise above the floor
    musicish: bool  # louder than plausible groove noise: music or quiet playing
    # What the classification was made from, carried along so that whatever
    # acts on a frame can say what it acted on. ``floor_dbfs`` is None until a
    # floor has been learned.
    level_dbfs: float = SILENCE_FLOOR_DBFS
    floor_dbfs: float | None = None

    @property
    def noisy(self) -> bool:
        """Anything but true silence at the floor: music, deadband, crackle."""
        return self.music or self.above_floor or not self.quiet


def classify(level_dbfs: float, floor_dbfs: float | None, config: StateConfig) -> Frame:
    """Judge one measured level against the thresholds and the noise floor.

    A ``floor_dbfs`` of ``None`` means none has been learned yet, and surface
    noise cannot be told from true silence: no quiet frame reads as
    above-floor, so quiet stretches resolve toward stopped and idle, which is
    where the floor gets learned.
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


class DensityMeter:
    """Fraction of frames matching a condition over the current window."""

    def __init__(self):
        self.restart(None)

    def restart(self, now: float | None) -> None:
        self._frames = 0
        self._hits = 0
        self._window_start = now

    def count(self, hit: bool, now: float) -> None:
        if self._window_start is None:
            self._window_start = now
        self._frames += 1
        if hit:
            self._hits += 1

    def window_elapsed(self, now: float) -> float:
        return 0.0 if self._window_start is None else now - self._window_start

    def fraction(self) -> float:
        return self._hits / self._frames if self._frames else 0.0


class RollingDensity:
    """Hit fraction over the trailing window of time, judged every frame.

    Unlike :class:`DensityMeter`'s consecutive windows, this can't miss a
    short dip that straddles a window boundary.
    """

    def __init__(self, window_s: float):
        self._window_s = window_s
        self._entries: deque[tuple[float, bool]] = deque()

    def count(self, hit: bool, now: float) -> None:
        self._entries.append((now, hit))
        cutoff = now - self._window_s
        while self._entries and self._entries[0][0] < cutoff:
            self._entries.popleft()

    def full(self, now: float) -> bool:
        """True once the trailing window is fully populated."""
        return bool(self._entries) and self._entries[0][0] <= now - self._window_s * 0.9

    def fraction(self) -> float:
        if not self._entries:
            return 0.0
        return sum(hit for _, hit in self._entries) / len(self._entries)

    def reset(self) -> None:
        self._entries.clear()


class Signal:
    """The audio source, measured and classified frame by frame."""

    def __init__(self, config: Config, source: AudioSource):
        self._config = config
        self._source = source
        self._floor = NoiseFloorTracker(
            quiet_threshold_dbfs=config.state.silence_threshold_dbfs
        )
        # Levels accumulate into one journal record per second; per-block
        # records would be most of the file's size for no added fidelity.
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

        ``learning`` says whether the noise floor should adopt this block:
        the floor is what the system sounds like with nothing playing, so it
        must not learn from music or from the gaps between tracks. The caller
        decides that, since only it knows what is playing.
        """
        block = self._source.read_latest(
            frames_for(self._config.audio.block_ms / 1000, self._source.sample_rate)
        )
        level = band_rms_dbfs(block, self._config.audio.sample_rate)
        if learning:
            self._floor.update(level)
        floor = self._floor.floor_dbfs if self._floor.learned else None
        self._trace(level, floor, now)
        return classify(level, floor, self._config.state)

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

    @property
    def stalled(self) -> bool:
        return self._source.stalled

    @property
    def finished(self) -> bool:
        return self._source.finished

    @property
    def overruns(self) -> int:
        return self._source.overruns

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
            self.flush(floor)
            self._stride = stride
        self._group.append(level)
        if len(self._group) < stride:
            return
        # The loudest block of the group, not the mean: the trace exists to
        # show what crossed a threshold, and averaging a needle drop into the
        # silence around it hides the one thing worth seeing at this
        # resolution.
        self._batch.append(round(max(self._group), 1))
        self._group.clear()
        if len(self._batch) >= per_record:
            self.flush(floor)

    def _note_quiet(self, level: float, now: float) -> None:
        if level <= self._config.state.silence_threshold_dbfs:
            if self._quiet_since is None:
                self._quiet_since = now
        else:
            self._quiet_since = None

    def _trace_shape(self, now: float) -> tuple[int, int]:
        """Blocks per journaled level, and levels per record.

        Playback is traced at full resolution, one record per second. A
        turntable spends its months quiet, and tracing that per block costs
        ~12 MB a day to say the room was silent, so quiet that has held long
        enough collapses to one level per ``idle_level_s``.

        The rule is the *duration* of quiet, never the instantaneous level:
        inter-track gaps and run-out grooves are quiet too, and they are the
        most analytically valuable stretches a journal holds. Waiting out
        :data:`_COARSEN_QUIET_MULTIPLE` times the longest window any rule
        judges quiet over means a stretch still under deliberation can never
        be sampled coarsely. Signal that never goes quiet (a locked groove, a
        line input left connected to something else) keeps full resolution
        for as long as it lasts, which is what someone reading that journal
        needs to see.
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
        cfg = self._config.state
        return _COARSEN_QUIET_MULTIPLE * max(
            cfg.idle_confirm_silence_s,
            cfg.gap_max_silence_s,
            cfg.run_out_min_silence_s,
        )

    def flush(self, floor: float | None = None) -> None:
        """Write out whatever the trace has accumulated."""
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
