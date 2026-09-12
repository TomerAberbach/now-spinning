"""WavRecorder: blocks in on one thread, a valid gapless WAV out."""

import logging
import wave
from pathlib import Path

import numpy as np
import pytest

from now_spinning.audio.recorder import WavRecorder


async def test_records_blocks_to_wav(tmp_path: Path) -> None:
    path = tmp_path / "session.wav"
    blocks = [np.full((100, 2), fill_value=i, dtype=np.int16) for i in (1, -2, 3000)]
    async with WavRecorder(path, sample_rate=44100, channels=2) as recorder:
        for block in blocks:
            recorder.on_block(block)

    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 2
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 44100
        frames = np.frombuffer(
            wav.readframes(wav.getnframes()), dtype=np.int16
        ).reshape(-1, 2)

    np.testing.assert_array_equal(frames, np.concatenate(blocks))


async def test_mono_blocks_reshaped(tmp_path: Path) -> None:
    path = tmp_path / "mono.wav"
    async with WavRecorder(path, sample_rate=8000, channels=1) as recorder:
        recorder.on_block(np.arange(50, dtype=np.int16))

    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 50


async def test_exit_drains_queued_blocks(tmp_path: Path) -> None:
    path = tmp_path / "drain.wav"
    recorder = WavRecorder(path, sample_rate=8000, channels=1)
    # Enqueue before the writer task starts, then stop immediately:
    # everything queued must still land in the file.
    recorder.on_block(np.ones(10, dtype=np.int16))
    recorder.on_block(np.ones(10, dtype=np.int16))
    async with recorder:
        pass

    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() == 20


async def test_a_worker_that_fails_is_journaled(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "no-such-dir" / "unwritable.wav"
    recorder = WavRecorder(path, sample_rate=8000, channels=1)

    with caplog.at_level(logging.ERROR, logger="now_spinning"):
        async with recorder:
            recorder.on_block(np.ones(10, dtype=np.int16))

    assert not path.exists()
    (message,) = caplog.messages
    assert message.startswith("Recording failed")
    assert "unwritable.wav" in message
