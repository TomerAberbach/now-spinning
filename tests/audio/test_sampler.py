"""Clip assembly for identification: downmix, resample, WAV encode."""

import io
import wave

import numpy as np

from record_keeper.audio.sampler import (
    downmix_mono,
    pcm_to_wav_bytes,
    resample_int16,
)

_SRC_RATE = 44_100
_DST_RATE = 8_000


def tone(hz: float, seconds: float = 1.0, rate: int = _SRC_RATE) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    return np.round(0.5 * np.sin(2 * np.pi * hz * t) * 32767).astype(np.int16)


def level_dbfs(mono: np.ndarray) -> float:
    rms = np.sqrt(np.mean(mono.astype(np.float64) ** 2)) / 32768
    return 20 * np.log10(rms) if rms > 0 else -np.inf


def test_downmix_averages_channels() -> None:
    stereo = np.array([[100, 300], [-200, 200]], dtype=np.int16)
    assert list(downmix_mono(stereo)) == [200, 0]


def test_downmix_passes_mono_through() -> None:
    mono = np.array([1, -2, 3], dtype=np.int16)
    assert list(downmix_mono(mono)) == [1, -2, 3]


def test_resample_preserves_audible_content() -> None:
    resampled = resample_int16(tone(1_000), _SRC_RATE, _DST_RATE)

    assert len(resampled) == _DST_RATE
    assert level_dbfs(resampled) > -12  # a half-scale sine survives the filter


def test_resample_rejects_frequencies_above_the_new_nyquist() -> None:
    # Without an anti-aliasing filter these fold back into the band the identifier
    # fingerprints — a 15 kHz tone would reappear at ~1 kHz at full strength,
    # and vinyl's broadband surface noise with it.
    for hz in (5_000, 10_000, 15_000, 20_000):
        folded = resample_int16(tone(hz), _SRC_RATE, _DST_RATE)
        assert level_dbfs(folded) < -40, f"{hz} Hz aliased into the band"


def test_resample_is_a_noop_at_the_same_rate() -> None:
    signal = tone(1_000)
    assert np.array_equal(resample_int16(signal, _SRC_RATE, _SRC_RATE), signal)


def test_resample_handles_an_empty_frame() -> None:
    assert resample_int16(np.zeros(0, dtype=np.int16), _SRC_RATE, _DST_RATE).size == 0


def test_wav_bytes_round_trip() -> None:
    mono = tone(440, seconds=0.1, rate=_DST_RATE)

    with wave.open(io.BytesIO(pcm_to_wav_bytes(mono, _DST_RATE))) as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == _DST_RATE
        decoded = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")

    assert np.array_equal(decoded, mono)
