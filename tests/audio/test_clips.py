import io
import wave

import numpy as np
import pytest

from now_spinning.audio.clips import (
    Clip,
    build_clip,
    downmix_mono,
    pcm_to_wav_bytes,
    read_clip,
    to_int16,
)
from now_spinning.audio.source import AudioSource
from tests.fakes import BufferSource


def test_downmix_averages_channels() -> None:
    stereo = np.array([[100, 300], [-200, 200]], dtype=np.int16)
    assert list(downmix_mono(stereo)) == [200, 0]


def test_downmix_passes_mono_through() -> None:
    mono = np.array([1, -2, 3], dtype=np.int16)
    assert list(downmix_mono(mono)) == [1, -2, 3]


def test_resample_preserves_a_tone_in_the_band() -> None:
    sent = resampled(tone(1_000))

    assert len(sent) == _DST_RATE
    assert level_dbfs(sent) > -12


def test_resample_rejects_frequencies_above_the_new_nyquist() -> None:
    for hz in (5_000, 10_000, 15_000, 20_000):
        assert level_dbfs(resampled(tone(hz))) < -40, f"{hz} Hz aliased into the band"


def level_dbfs(mono: np.ndarray) -> float:
    rms = np.sqrt(np.mean(mono.astype(np.float64) ** 2)) / 32768
    return 20 * np.log10(rms) if rms > 0 else -np.inf


def test_resample_is_a_noop_at_the_same_rate() -> None:
    signal = tone(1_000, rate=_DST_RATE)
    assert np.array_equal(resampled(signal, rate=_DST_RATE), signal)


def test_resample_handles_empty_pcm() -> None:
    assert resampled(np.zeros(0, dtype=np.int16)).size == 0


_SRC_RATE = 44_100


def resampled(mono: np.ndarray, rate: int = _SRC_RATE) -> np.ndarray:
    clip = clip_from(BufferSource(mono, sample_rate=rate))
    with wave.open(io.BytesIO(clip.wav)) as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")


def test_wav_bytes_round_trip() -> None:
    mono = tone(440, seconds=0.1, rate=_DST_RATE)

    with wave.open(io.BytesIO(pcm_to_wav_bytes(mono, _DST_RATE))) as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == _DST_RATE
        decoded = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")

    assert np.array_equal(decoded, mono)


def test_int16_cast_clamps_the_filter_overshoot() -> None:
    over = np.array([38_552.0, -38_552.0, 1_000.0])

    assert list(to_int16(over)) == [32_767, -32_768, 1_000]


def test_clip_measures_what_went_out() -> None:
    source = BufferSource(tone(1_000))

    measurement = clip_from(source).measurement

    assert measurement.rate == _DST_RATE
    assert measurement.samples == _DST_RATE
    assert measurement.clamped == 0
    assert -10 < measurement.rms_dbfs < -8
    assert -7 < measurement.peak_dbfs < -5


def test_clip_measures_the_antialias_filter() -> None:
    above_measurement = clip_from(BufferSource(tone(15_000))).measurement
    within_measurement = clip_from(BufferSource(tone(1_000))).measurement

    assert (
        above_measurement.above_cutoff_db is not None
        and above_measurement.above_cutoff_db > -1
    )
    assert (
        above_measurement.antialias_loss_db is not None
        and above_measurement.antialias_loss_db > 40
    )
    assert (
        within_measurement.above_cutoff_db is not None
        and within_measurement.above_cutoff_db < -40
    )
    assert (
        within_measurement.antialias_loss_db is not None
        and within_measurement.antialias_loss_db < 1
    )


def test_a_clip_no_filter_ran_over_reports_no_filtering() -> None:
    at_rate_measurement = clip_from(
        BufferSource(tone(1_000, rate=_DST_RATE), sample_rate=_DST_RATE)
    ).measurement

    assert at_rate_measurement.antialias_loss_db is None
    assert at_rate_measurement.above_cutoff_db is None
    assert at_rate_measurement.rms_dbfs < -8


def test_a_clip_at_full_scale_is_not_counted_as_clamped() -> None:
    rate = _SRC_RATE
    t = np.arange(rate) / rate
    full_scale = np.round(32_767 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)

    assert clip_from(BufferSource(full_scale)).measurement.clamped == 0


def test_clip_reports_a_short_read() -> None:
    measurement = clip_from(BufferSource(tone(1_000, seconds=0.25))).measurement

    assert measurement.samples == _DST_RATE // 4


_DST_RATE = 8_000


@pytest.mark.parametrize(
    ("stretch", "expected_samples"),
    [(1.005, 8_040), (0.995, 7_960)],
    ids=["slowed", "sped up"],
)
def test_a_stretched_clip_plays_longer_or_shorter_by_its_stretch(
    stretch: float, expected_samples: int
) -> None:
    unmixed_clip = read_clip(
        BufferSource(tone(1_000, rate=_DST_RATE), sample_rate=_DST_RATE), seconds=1.0
    )

    clip = build_clip(unmixed_clip, stretch=stretch)

    assert clip.measurement.samples == expected_samples


def test_clip_counts_the_samples_that_would_not_fit() -> None:
    rate = _SRC_RATE
    t = np.arange(rate) / rate
    square = (np.sign(np.sin(2 * np.pi * 220 * t)) * 32_700).astype(np.int16)

    measurement = clip_from(BufferSource(square)).measurement

    assert measurement.clamped > 0
    assert measurement.peak_dbfs == 0.0


def test_clip_measures_the_channels_before_the_downmix() -> None:
    music = tone(1_000)
    balanced = np.stack([music, music], axis=1)
    one_dead = np.stack([music, np.zeros_like(music)], axis=1)

    balanced_measurement = clip_from(BufferSource(balanced)).measurement
    one_dead_measurement = clip_from(BufferSource(one_dead)).measurement

    assert balanced_measurement.channel_imbalance_db == 0.0
    assert one_dead_measurement.channel_imbalance_db > 60
    assert one_dead_measurement.rms_dbfs < -14


def tone(hz: float, seconds: float = 1.0, rate: int = _SRC_RATE) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    return np.round(0.5 * np.sin(2 * np.pi * hz * t) * 32767).astype(np.int16)


def clip_from(source: AudioSource) -> Clip:
    return build_clip(read_clip(source, seconds=1.0))
