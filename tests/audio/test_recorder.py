"""WavRecorder: blocks in on one thread, a valid gapless WAV out."""

import wave
from pathlib import Path

import numpy as np

from record_keeper.audio.recorder import WavRecorder


async def test_records_blocks_to_wav(tmp_path: Path) -> None:
    path = tmp_path / "session.wav"
    recorder = WavRecorder(path, sample_rate=44100, channels=2)
    await recorder.start()

    blocks = [np.full((100, 2), fill_value=i, dtype=np.int16) for i in (1, -2, 3000)]
    for block in blocks:
        recorder.on_block(block)
    await recorder.stop()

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
    recorder = WavRecorder(path, sample_rate=8000, channels=1)
    await recorder.start()
    recorder.on_block(np.arange(50, dtype=np.int16))
    await recorder.stop()

    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getnframes() == 50


async def test_stop_drains_queued_blocks(tmp_path: Path) -> None:
    path = tmp_path / "drain.wav"
    recorder = WavRecorder(path, sample_rate=8000, channels=1)
    # Enqueue before the writer task starts, then stop immediately:
    # everything queued must still land in the file.
    recorder.on_block(np.ones(10, dtype=np.int16))
    recorder.on_block(np.ones(10, dtype=np.int16))
    await recorder.start()
    await recorder.stop()

    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() == 20
