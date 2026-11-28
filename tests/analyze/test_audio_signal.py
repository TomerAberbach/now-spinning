from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from now_spinning import journal
from now_spinning.analyze.audio_signal import (
    AudioSourceSignal,
    FloorAdoption,
    classify,
    coarsen_after_s,
)
from now_spinning.audio.levels import LOWEST_LEVEL_DBFS
from now_spinning.audio.pcm import Pcm
from now_spinning.audio.source import AudioSource
from now_spinning.config import Config, TurntableConfig
from now_spinning.journal.reader import of_kind
from now_spinning.process import build_signal


def test_no_adopted_floor_leaves_nothing_above_it() -> None:
    classification = classify(-90.0, None, TurntableConfig())
    assert classification.quiet and not classification.above_floor


def test_surface_noise_reads_above_an_adopted_floor() -> None:
    classification = classify(-80.0, -95.0, TurntableConfig())
    assert classification.quiet and classification.above_floor


@pytest.mark.parametrize(
    ("level", "no_signal"),
    [(LOWEST_LEVEL_DBFS, True), (-110.0, False)],
    ids=["digital zeros", "the quietest groove"],
)
def test_digital_zeros_are_quiet_with_no_signal(level: float, no_signal: bool) -> None:
    classification = classify(level, -95.0, TurntableConfig())
    assert classification.quiet
    assert classification.no_signal is no_signal


def test_a_seeded_floor_classifies_the_first_block_it_ever_sees() -> None:
    def traced_level(block: Pcm, rate: int) -> float:
        return -83.0

    signal = build_signal(
        Config(), _Blocks(), measure=traced_level, noise_floor_dbfs=-95.0
    )

    assert signal.classify(0.0, adoption=FloorAdoption.NONE).above_floor


@pytest.mark.parametrize(
    ("adoption", "floor"),
    [
        (FloorAdoption.ANY, pytest.approx(-94.8, abs=0.05)),
        (FloorAdoption.QUIETER, -95.0),
        (FloorAdoption.NONE, -95.0),
    ],
)
def test_a_block_louder_than_the_floor_raises_it_only_when_any_is_adopted(
    adoption: FloorAdoption, floor: object
) -> None:
    def groove_noise(block: Pcm, rate: int) -> float:
        return -85.0

    signal = build_signal(
        Config(), _Blocks(), measure=groove_noise, noise_floor_dbfs=-95.0
    )

    signal.classify(0.0, adoption=adoption)

    assert signal.classify(0.1, adoption=FloorAdoption.NONE).floor_dbfs == floor


@pytest.mark.parametrize("adoption", [FloorAdoption.ANY, FloorAdoption.QUIETER])
def test_a_block_quieter_than_the_floor_lowers_it_whenever_it_adopts(
    adoption: FloorAdoption,
) -> None:
    def lifted_needle(block: Pcm, rate: int) -> float:
        return -105.0

    signal = build_signal(
        Config(), _Blocks(), measure=lifted_needle, noise_floor_dbfs=-95.0
    )

    signal.classify(0.0, adoption=adoption)
    floor = signal.classify(0.1, adoption=FloorAdoption.NONE).floor_dbfs

    assert floor is not None and floor < -95.0


def test_a_classification_keeps_the_level_and_floor_it_was_made_from() -> None:
    classification = classify(-30.0, -95.0, TurntableConfig())
    assert (classification.level_dbfs, classification.floor_dbfs) == (-30.0, -95.0)


def test_playback_is_traced_a_block_at_a_time(journal_file: Path) -> None:
    entries = trace(journal_file, [float(level) for level in range(-60, -50)])

    (entry,) = entries
    assert entry["block_ms"] == 100
    assert entry["dbfs"] == [float(level) for level in range(-60, -50)]


def test_sustained_quiet_is_traced_a_second_at_a_time(journal_file: Path) -> None:
    coarsen_after = int(_coarsen_blocks())
    entries = trace(journal_file, [QUIET] * (coarsen_after + 600))

    assert shapes(entries) == [(100, 10)] * (coarsen_after // 10) + [(1000, 60)]
    assert entries[-1]["dbfs"] == [QUIET] * 60


def shapes(entries: list[dict[str, Any]]) -> list[tuple[int, int]]:
    return [(r["block_ms"], len(r["dbfs"])) for r in entries]


def test_returning_signal_closes_the_coarse_batch_off(journal_file: Path) -> None:
    entries = trace(
        journal_file, [QUIET] * (int(_coarsen_blocks()) + 20) + [MUSIC] * 10
    )

    coarse, fine = entries[-2:]
    assert (coarse["block_ms"], coarse["dbfs"]) == (1000, [QUIET, QUIET])
    assert (fine["block_ms"], fine["dbfs"]) == (100, [MUSIC] * 10)


def test_an_inter_track_gap_keeps_full_resolution(journal_file: Path) -> None:
    gap = [QUIET] * 60  # 6 s: past max_gap_silence_s (4), short of the wait
    entries = trace(journal_file, [MUSIC] * 10 + gap + [MUSIC] * 10)

    assert {entry["block_ms"] for entry in entries} == {100}


MUSIC = -30.0


def test_signal_that_never_goes_quiet_keeps_full_resolution(journal_file: Path) -> None:
    entries = trace(journal_file, [SURFACE] * (int(_coarsen_blocks()) + 100))

    assert {entry["block_ms"] for entry in entries} == {100}


def _coarsen_blocks() -> int:
    config = Config()
    after = coarsen_after_s(config.turntable)
    return round(after * 1000 / config.audio.block_ms)


SURFACE = -78.0
"""Above max_quiet_dbfs (-80), so never quiet."""


def test_the_wait_outlasts_every_window_a_rule_judges_quiet_over(
    journal_file: Path,
) -> None:
    turntable_config = TurntableConfig()
    longest = max(
        turntable_config.min_idle_silence_s,
        turntable_config.max_gap_silence_s,
        turntable_config.min_run_out_silence_s,
    )
    still_judged = round(longest * 1000 / Config().audio.block_ms)

    entries = trace(journal_file, [QUIET] * still_judged)

    assert {entry["block_ms"] for entry in entries} == {100}


def trace(journal_file: Path, levels: Sequence[float]) -> list[dict[str, Any]]:
    current = {"level": 0.0}

    def traced_level(block: Pcm, rate: int) -> float:
        return current["level"]

    signal = build_signal(Config(), _Blocks(), measure=traced_level)
    for tick, level in enumerate(levels):
        current["level"] = level
        signal.classify(tick * DT, adoption=FloorAdoption.NONE)
    signal.flush()
    journal.close()
    return of_kind(journal_file, "levels")


class _Blocks(AudioSource):
    sample_rate = 44100
    channels = 1

    @property
    def dropped_blocks(self) -> int:
        return 0

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((10, self.channels), dtype=np.int16)


DT = 0.1
"""One block at the default block_ms."""
QUIET = -90.0
"""Below max_quiet_dbfs (-80)."""


def test_dropped_blocks_are_journaled_as_the_count_grows(journal_file: Path) -> None:
    source = _Dropping()
    signal = observing_signal(source)

    source.dropped = 3
    signal.classify(100.0, adoption=FloorAdoption.NONE)
    source.dropped = 5
    # Inside the 60 s reporting interval.
    signal.classify(120.0, adoption=FloorAdoption.NONE)
    signal.classify(200.0, adoption=FloorAdoption.NONE)

    reported = journaled_dropped_blocks(journal_file)
    assert [(r["total"], r["since_last"]) for r in reported] == [(3, 3), (5, 2)]


def test_drops_in_the_first_interval_are_journaled_at_once(
    journal_file: Path,
) -> None:
    source = _Dropping()
    signal = observing_signal(source)

    source.dropped = 2
    signal.classify(1.0, adoption=FloorAdoption.NONE)

    reported = journaled_dropped_blocks(journal_file)
    assert [(r["total"], r["since_last"]) for r in reported] == [(2, 2)]


def test_a_healthy_interface_journals_nothing(journal_file: Path) -> None:
    signal = observing_signal(_Dropping())

    signal.classify(100.0, adoption=FloorAdoption.NONE)
    signal.classify(500.0, adoption=FloorAdoption.NONE)

    assert journaled_dropped_blocks(journal_file) == []


class _Dropping(_Blocks):
    def __init__(self) -> None:
        self.dropped = 0

    @property
    def dropped_blocks(self) -> int:
        return self.dropped


def observing_signal(source: _Blocks) -> AudioSourceSignal:
    return build_signal(Config(), source)


def journaled_dropped_blocks(journal_file: Path) -> list[dict[str, Any]]:
    journal.close()
    return of_kind(journal_file, "audio.dropped_blocks")
