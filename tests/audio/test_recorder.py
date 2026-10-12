import logging
import wave
from pathlib import Path

import numpy as np
import pytest

from now_spinning import journal
from now_spinning.audio.recorder import (
    Recorder,
    RecordingInProgress,
    RecordingRefused,
    RecordingSaved,
)
from now_spinning.config import AudioConfig


async def test_records_the_blocks_for_as_long_as_asked(journal_file: Path) -> None:
    async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
        started = started_recording(recorder, 0.05)
        recorder.on_block(np.ones(10, dtype=np.int16))
        saved = await started.finished
        recorder.on_block(np.ones(10, dtype=np.int16))

    assert saved == RecordingSaved(journal_file.with_suffix(".wav"))
    assert frames_in(journal_file.with_suffix(".wav")) == 10


async def test_exit_saves_a_recording_cut_short(journal_file: Path) -> None:
    async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
        started = started_recording(recorder, 3600)
        recorder.on_block(np.ones(10, dtype=np.int16))

    assert started.finished.result() == RecordingSaved(journal_file.with_suffix(".wav"))
    assert frames_in(journal_file.with_suffix(".wav")) == 10


@pytest.mark.usefixtures("journal_file")
async def test_a_second_recording_is_refused_while_one_runs() -> None:
    async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
        started_recording(recorder, 3600)

        refused = recorder.record(60)

    assert isinstance(refused, RecordingRefused)
    assert refused.reason == "recording"


@pytest.mark.usefixtures("journal_file")
async def test_a_recording_after_exit_is_refused() -> None:
    async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
        pass

    refused = recorder.record(60)

    assert isinstance(refused, RecordingRefused)
    assert refused.reason == "stopping"


@pytest.mark.usefixtures("journal_file")
@pytest.mark.parametrize("record_s", [0, -1, 3601])
async def test_a_duration_out_of_bounds_is_refused(record_s: float) -> None:
    async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
        refused = recorder.record(record_s)

    assert isinstance(refused, RecordingRefused)
    assert refused.reason == "duration"


async def test_a_recording_is_refused_while_no_journal_files_are_written(
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal.configure()

    with caplog.at_level(logging.INFO, logger="now_spinning"):
        async with Recorder(AudioConfig(sample_rate=8000, channels=1)) as recorder:
            refused = recorder.record(60)

    assert isinstance(refused, RecordingRefused)
    assert refused.reason == "journal_off"
    assert caplog.messages[-1].startswith("Recording refused")


def started_recording(recorder: Recorder, record_s: float) -> RecordingInProgress:
    started = recorder.record(record_s)
    assert isinstance(started, RecordingInProgress)
    return started


def frames_in(path: Path) -> int:
    with wave.open(str(path), "rb") as wav:
        return wav.getnframes()
