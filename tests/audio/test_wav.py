import asyncio
import logging
import wave
from pathlib import Path

import numpy as np
import pytest

from now_spinning.audio.pcm import Pcm
from now_spinning.audio.wav import WavAudioSource, WavWriter
from now_spinning.journal import Recording
from now_spinning.journal.writer import JournalFile
from tests import fakes


async def test_records_blocks_to_wav(tmp_path: Path) -> None:
    path = tmp_path / "session.wav"
    blocks = [np.full((100, 2), fill_value=i, dtype=np.int16) for i in (1, -2, 3000)]
    async with WavWriter(
        recording_at(path), sample_rate=44100, channels=2
    ) as wav_writer:
        for block in blocks:
            wav_writer.on_block(block)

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
    async with WavWriter(
        recording_at(path), sample_rate=8000, channels=1
    ) as wav_writer:
        wav_writer.on_block(np.arange(50, dtype=np.int16))

    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 50


async def test_exit_drains_queued_blocks(tmp_path: Path) -> None:
    path = tmp_path / "drain.wav"
    wav_writer = WavWriter(recording_at(path), sample_rate=8000, channels=1)
    wav_writer.on_block(np.ones(10, dtype=np.int16))
    wav_writer.on_block(np.ones(10, dtype=np.int16))
    async with wav_writer:
        pass

    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() == 20


async def test_a_worker_that_fails_is_journaled(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    wav_writer = WavWriter(unwritable(tmp_path), sample_rate=8000, channels=1)

    with caplog.at_level(logging.ERROR, logger="now_spinning"):
        async with wav_writer:
            wav_writer.on_block(np.ones(10, dtype=np.int16))

    (message,) = caplog.messages
    assert message.startswith("Recording failed")
    assert "unwritable.wav" in message
    assert wav_writer.failure is not None


async def test_a_failure_while_recording_is_journaled_before_exit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="now_spinning"):
        async with WavWriter(
            unwritable(tmp_path), sample_rate=8000, channels=1
        ) as wav_writer:
            wav_writer.on_block(np.ones(10, dtype=np.int16))
            await logged(caplog, "Recording failed")
            (message,) = caplog.messages

    assert message.startswith("Recording failed")


async def test_a_thread_that_fails_ends_before_exit(tmp_path: Path) -> None:
    async with WavWriter(
        unwritable(tmp_path), sample_rate=8000, channels=1
    ) as wav_writer:
        wav_writer.on_block(np.ones(10, dtype=np.int16))

        await asyncio.wait_for(wav_writer.ended(), timeout=1)

        assert wav_writer.failure is not None


def unwritable(tmp_path: Path) -> Recording:
    path = tmp_path / "unwritable.wav"
    path.touch()
    return Recording(path, path.open("rb"), JournalFile())


async def test_blocks_dropped_while_the_disk_falls_behind_are_written_as_zeros(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "behind.wav"
    wav_writer = WavWriter(
        recording_at(path), sample_rate=10, channels=1, max_queued_blocks=1
    )
    wav_writer.on_block(np.full(10, 1, dtype=np.int16))
    wav_writer.on_block(np.full(10, 2, dtype=np.int16))

    with caplog.at_level(logging.DEBUG, logger="now_spinning"):
        async with wav_writer:
            await logged(caplog, "Recording wrote its first block")
            wav_writer.on_block(np.full(10, 3, dtype=np.int16))

    assert any(
        message.startswith("Recording fell behind the disk")
        and "padded_s=1.0" in message
        for message in caplog.messages
    )
    with wave.open(str(path), "rb") as wav:
        frames = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
    assert frames.tolist() == [1] * 10 + [0] * 10 + [3] * 10


def test_a_wav_deeper_than_16_bits_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "deep.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(3)
        wav.setframerate(1000)
        wav.writeframes(bytes(30))

    with pytest.raises(ValueError, match="got 24-bit"):
        WavAudioSource(str(path))


async def test_a_recording_cut_off_mid_frame_replays_its_whole_frames(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cut.wav"
    write_wav(path, np.ones((100, 2), dtype=np.int16), rate=1000)
    with path.open("r+b") as file:
        file.truncate(path.stat().st_size - 3)
    clock = fakes.Clock()
    async with WavAudioSource(str(path), clock=clock) as source:
        clock.now = 1.0

        assert source.read_latest(100).tolist() == [[0, 0]] + [[1, 1]] * 99


def test_a_looped_replay_before_starting_reads_zeros(tmp_path: Path) -> None:
    source = WavAudioSource(str(counting_wav(tmp_path)), loop=True)

    assert source.read_latest(10).ravel().tolist() == [0] * 10


@pytest.mark.parametrize(
    ("played_s", "frames", "latest"),
    [
        pytest.param(0.0055, 10, [0] * 5 + [*range(5)], id="only-what-played"),
        pytest.param(0.1055, 10, [*range(95, 100), *range(5)], id="across-the-end"),
        pytest.param(
            0.2955,
            200,
            [*range(95, 100), *range(100), *range(95)],
            id="longer-than-the-file",
        ),
        pytest.param(0.0505, 0, [], id="zero-frames"),
    ],
)
async def test_a_looped_replay_reads_back_from_where_it_has_played_to(
    tmp_path: Path, played_s: float, frames: int, latest: list[int]
) -> None:
    clock = fakes.Clock()
    source = WavAudioSource(str(counting_wav(tmp_path)), loop=True, clock=clock)
    async with source:
        clock.now = played_s

        assert source.read_latest(frames).ravel().tolist() == latest


def recording_at(path: Path) -> Recording:
    return Recording(path, path.open("xb"), JournalFile())


def counting_wav(tmp_path: Path) -> Path:
    """100 frames at 1 kHz, each holding its own index."""
    path = tmp_path / "counting.wav"
    write_wav(path, np.arange(100, dtype=np.int16).reshape(-1, 1), rate=1000)
    return path


def write_wav(path: Path, frames: Pcm, *, rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(frames.shape[1])
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames.tobytes())


async def logged(caplog: pytest.LogCaptureFixture, prefix: str) -> None:
    """Waits for the recorder's thread to log a message starting with ``prefix``."""
    for _ in range(100):
        if any(message.startswith(prefix) for message in caplog.messages):
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Nothing logged starting with {prefix!r}")
