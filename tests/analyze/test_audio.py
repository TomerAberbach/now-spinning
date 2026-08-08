"""Layer 1: frame classification and the level trace's resolution."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from now_spinning import journal
from now_spinning.analyze.audio import AudioSourceSignal, classify
from now_spinning.audio import Pcm
from now_spinning.audio.capture import AudioSource
from now_spinning.config import Config, TurntableConfig

DT = 0.1  # 100 ms analysis frames

MUSIC = -30.0
QUIET = -90.0  # below the silence threshold (-80 by default)
SURFACE = -78.0  # not quiet, but nothing like music


class _Blocks(AudioSource):
    """A source whose blocks are whatever the patched measurement says."""

    sample_rate = 44100
    channels = 1

    @property
    def finished(self) -> bool:
        return False

    @property
    def stalled(self) -> bool:
        return False

    @property
    def dropped_blocks(self) -> int:
        return 0

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((10, self.channels), dtype=np.int16)


def trace(journal_file: Path, levels: Sequence[float]) -> list[dict[str, Any]]:
    """Observe a run of levels and return the ``levels`` entries journaled."""
    current = {"level": 0.0}

    def traced_level(frame: Pcm, rate: int) -> float:
        return current["level"]

    signal = AudioSourceSignal(Config(), _Blocks(), measure=traced_level)
    for tick, level in enumerate(levels):
        current["level"] = level
        signal.observe(tick * DT, learning=False)
    signal.flush()
    journal.close()
    return [
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "levels"
    ]


def shapes(entries: list[dict[str, Any]]) -> list[tuple[int, int]]:
    return [(r["block_ms"], len(r["dbfs"])) for r in entries]


# -- classification -------------------------------------------------------------


def test_no_learned_floor_leaves_nothing_above_it() -> None:
    """Without a floor, surface noise and true silence can't be told apart."""
    frame = classify(-90.0, None, TurntableConfig())
    assert frame.quiet and not frame.above_floor


def test_surface_noise_reads_above_a_learned_floor() -> None:
    frame = classify(-80.0, -95.0, TurntableConfig())
    assert frame.quiet and frame.above_floor


def test_a_seeded_floor_classifies_the_first_block_it_ever_sees() -> None:
    # A replay's trace opens on the needle drop, so nothing quiet precedes the
    # first gap. Learning from that gap alone would put the floor in it and
    # read it as true silence.
    def traced_level(frame: Pcm, rate: int) -> float:
        return -83.0

    signal = AudioSourceSignal(
        Config(), _Blocks(), measure=traced_level, noise_floor_dbfs=-95.0
    )

    assert signal.observe(0.0, learning=False).above_floor


def test_a_frame_carries_what_it_was_classified_from() -> None:
    frame = classify(-30.0, -95.0, TurntableConfig())
    assert (frame.level_dbfs, frame.floor_dbfs) == (-30.0, -95.0)


# -- the level trace ------------------------------------------------------------


def test_playback_is_traced_a_block_at_a_time(journal_file: Path) -> None:
    entries = trace(journal_file, [float(level) for level in range(-60, -50)])

    (record,) = entries
    assert record["block_ms"] == 100
    assert record["dbfs"] == [float(level) for level in range(-60, -50)]


def test_settled_quiet_is_traced_a_second_at_a_time(journal_file: Path) -> None:
    """The state a turntable spends its months in costs a tenth as much."""
    coarsen_after = int(_coarsen_blocks())
    entries = trace(journal_file, [QUIET] * (coarsen_after + 600))

    assert shapes(entries) == [(100, 10)] * (coarsen_after // 10) + [(1000, 60)]
    # The loudest block of each second: an average would bury a needle drop.
    assert entries[-1]["dbfs"] == [QUIET] * 60


def test_returning_signal_closes_the_coarse_batch_off(journal_file: Path) -> None:
    """A record's block_ms has to fit every level in it."""
    entries = trace(
        journal_file, [QUIET] * (int(_coarsen_blocks()) + 20) + [MUSIC] * 10
    )

    coarse, fine = entries[-2:]
    assert (coarse["block_ms"], coarse["dbfs"]) == (1000, [QUIET, QUIET])
    assert (fine["block_ms"], fine["dbfs"]) == (100, [MUSIC] * 10)


def test_an_inter_track_gap_keeps_full_resolution(journal_file: Path) -> None:
    """The trace coarsens on how long quiet has held, never on the level.

    Gaps and run-out grooves are quiet too, and they are the stretches a
    journal is read for — a rule that coarsened on the current frame would
    throw away exactly the evidence gap detection is replayed against.
    """
    gap = [QUIET] * 60  # 6 s: longer than max_gap_silence_s, shorter than the wait
    entries = trace(journal_file, [MUSIC] * 10 + gap + [MUSIC] * 10)

    assert {record["block_ms"] for record in entries} == {100}


def test_signal_that_never_goes_quiet_keeps_full_resolution(journal_file: Path) -> None:
    """A locked groove is what someone reads that journal to find."""
    entries = trace(journal_file, [SURFACE] * (int(_coarsen_blocks()) + 100))

    assert {record["block_ms"] for record in entries} == {100}


def test_the_wait_outlasts_every_window_a_rule_judges_quiet_over(
    journal_file: Path,
) -> None:
    """No stretch still under deliberation may be sampled coarsely."""
    cfg = TurntableConfig()
    longest = max(
        cfg.min_idle_silence_s, cfg.max_gap_silence_s, cfg.min_run_out_silence_s
    )
    still_judged = round(longest * 1000 / Config().audio.block_ms)

    entries = trace(journal_file, [QUIET] * still_judged)

    assert {record["block_ms"] for record in entries} == {100}


def _coarsen_blocks() -> int:
    """Blocks of quiet before the trace coarsens, at the default block_ms."""
    config = Config()
    after = AudioSourceSignal(config, _Blocks()).coarsen_after_s
    return round(after * 1000 / config.audio.block_ms)


# -- a capture interface dropping blocks ----------------------------------------


class _Dropping(_Blocks):
    """A source whose dropped-block count the test moves."""

    def __init__(self) -> None:
        self.dropped = 0

    @property
    def dropped_blocks(self) -> int:
        return self.dropped


def journaled_dropped_blocks(journal_file: Path) -> list[dict[str, Any]]:
    journal.close()
    return [
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "audio.dropped_blocks"
    ]


def observing_signal(source: _Blocks) -> AudioSourceSignal:
    return AudioSourceSignal(Config(), source)


def test_dropped_blocks_are_journaled_as_the_count_grows(journal_file: Path) -> None:
    source = _Dropping()
    signal = observing_signal(source)

    source.dropped = 3
    signal.observe(100.0, learning=False)
    source.dropped = 5
    signal.observe(120.0, learning=False)  # inside the reporting interval
    signal.observe(200.0, learning=False)

    reported = journaled_dropped_blocks(journal_file)
    assert [(r["total"], r["since_last"]) for r in reported] == [(3, 3), (5, 2)]


def test_a_healthy_interface_journals_nothing(journal_file: Path) -> None:
    signal = observing_signal(_Dropping())

    signal.observe(100.0, learning=False)
    signal.observe(500.0, learning=False)

    assert journaled_dropped_blocks(journal_file) == []
