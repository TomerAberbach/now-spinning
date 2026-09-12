"""Clip assembly for identification: downmix, resample, WAV encode."""

import io
import wave

import numpy as np

from now_spinning.audio.clips import (
    build_clip,
    downmix_mono,
    pcm_to_wav_bytes,
    to_int16,
)
from tests.fakes import BufferSource

_SRC_RATE = 44_100
_DST_RATE = 8_000


def tone(hz: float, seconds: float = 1.0, rate: int = _SRC_RATE) -> np.ndarray:
    t = np.arange(int(rate * seconds)) / rate
    return np.round(0.5 * np.sin(2 * np.pi * hz * t) * 32767).astype(np.int16)


def level_dbfs(mono: np.ndarray) -> float:
    rms = np.sqrt(np.mean(mono.astype(np.float64) ** 2)) / 32768
    return 20 * np.log10(rms) if rms > 0 else -np.inf


def resampled(mono: np.ndarray, rate: int = _SRC_RATE) -> np.ndarray:
    """The samples a clip built from ``mono`` at ``rate`` is sent as."""
    clip = build_clip(BufferSource(mono, sample_rate=rate), seconds=1.0)
    with wave.open(io.BytesIO(clip.wav)) as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")


def test_downmix_averages_channels() -> None:
    stereo = np.array([[100, 300], [-200, 200]], dtype=np.int16)
    assert list(downmix_mono(stereo)) == [200, 0]


def test_downmix_passes_mono_through() -> None:
    mono = np.array([1, -2, 3], dtype=np.int16)
    assert list(downmix_mono(mono)) == [1, -2, 3]


def test_resample_preserves_audible_content() -> None:
    sent = resampled(tone(1_000))

    assert len(sent) == _DST_RATE
    assert level_dbfs(sent) > -12  # a half-scale sine survives the filter


def test_resample_rejects_frequencies_above_the_new_nyquist() -> None:
    # Without an anti-aliasing filter these fold back into the band the identifier
    # fingerprints — a 15 kHz tone would reappear at ~1 kHz at full strength,
    # and vinyl's broadband surface noise with it.
    for hz in (5_000, 10_000, 15_000, 20_000):
        assert level_dbfs(resampled(tone(hz))) < -40, f"{hz} Hz aliased into the band"


def test_resample_is_a_noop_at_the_same_rate() -> None:
    signal = tone(1_000, rate=_DST_RATE)
    assert np.array_equal(resampled(signal, rate=_DST_RATE), signal)


def test_resample_handles_an_empty_frame() -> None:
    assert resampled(np.zeros(0, dtype=np.int16)).size == 0


def test_wav_bytes_round_trip() -> None:
    mono = tone(440, seconds=0.1, rate=_DST_RATE)

    with wave.open(io.BytesIO(pcm_to_wav_bytes(mono, _DST_RATE))) as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == _DST_RATE
        decoded = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")

    assert np.array_equal(decoded, mono)


def test_int16_cast_clamps_the_filter_overshoot() -> None:
    # The filter rings on a signal already near full scale, and an
    # out-of-range float cast to int16 wraps: the peak comes back with its
    # sign flipped, in the middle of the audio being fingerprinted.
    over = np.array([38_552.0, -38_552.0, 1_000.0])

    assert list(to_int16(over)) == [32_767, -32_768, 1_000]


def test_clip_measures_what_went_out() -> None:
    source = BufferSource(tone(1_000))

    measured = build_clip(source, seconds=1.0).measurement

    assert measured.rate == _DST_RATE
    assert measured.samples == _DST_RATE
    assert measured.clamped == 0
    assert -10 < measured.rms_dbfs < -8  # a half-scale sine, 3 dB under its peak
    assert -7 < measured.peak_dbfs < -5


def test_clip_measures_the_antialias_filter() -> None:
    # A tone above the cutoff is what the filter exists to remove, so it
    # accounts for the whole signal and the filter takes the level with it.
    above = build_clip(BufferSource(tone(15_000)), seconds=1.0).measurement
    within = build_clip(BufferSource(tone(1_000)), seconds=1.0).measurement

    assert above.above_cutoff_db is not None and above.above_cutoff_db > -1
    assert above.antialias_loss_db is not None and above.antialias_loss_db > 40
    assert within.above_cutoff_db is not None and within.above_cutoff_db < -40
    assert within.antialias_loss_db is not None and within.antialias_loss_db < 1


def test_a_clip_no_filter_ran_over_reports_no_filtering() -> None:
    # A source already at the fingerprint rate is not resampled, and zeroes
    # here would read as the filter's own tell for a band-limited clip.
    at_rate = build_clip(
        BufferSource(tone(1_000, rate=_DST_RATE), sample_rate=_DST_RATE), seconds=1.0
    ).measurement

    assert at_rate.antialias_loss_db is None
    assert at_rate.above_cutoff_db is None
    assert at_rate.rms_dbfs < -8  # measured all the same


def test_a_clip_at_full_scale_is_not_counted_as_clamped() -> None:
    # Clamping is damage, and a sample that rounds to full scale on its own
    # lost nothing. Only what the clamp changed counts.
    rate = _SRC_RATE
    t = np.arange(rate) / rate
    full_scale = np.round(32_767 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)

    assert build_clip(BufferSource(full_scale), seconds=1.0).measurement.clamped == 0


def test_clip_reports_a_short_read() -> None:
    measured = build_clip(
        BufferSource(tone(1_000, seconds=0.25)), seconds=1.0
    ).measurement

    assert measured.samples == _DST_RATE // 4


def test_clip_counts_the_samples_that_would_not_fit() -> None:
    rate = _SRC_RATE
    t = np.arange(rate) / rate
    square = (np.sign(np.sin(2 * np.pi * 220 * t)) * 32_700).astype(np.int16)

    measured = build_clip(BufferSource(square), seconds=1.0).measurement

    assert measured.clamped > 0
    assert measured.peak_dbfs == 0.0


def test_clip_measures_the_channels_before_the_downmix() -> None:
    # A cartridge channel out arrives as music 6 dB down, which the downmix
    # averages into something a quiet passage looks exactly like.
    music = tone(1_000)
    balanced = np.stack([music, music], axis=1)
    one_dead = np.stack([music, np.zeros_like(music)], axis=1)

    even = build_clip(BufferSource(balanced), seconds=1.0).measurement
    dead = build_clip(BufferSource(one_dead), seconds=1.0).measurement

    assert even.channel_imbalance_db == 0.0
    assert dead.channel_imbalance_db > 60
    # And the downmix hides it: the level alone reads as a quiet passage.
    assert dead.rms_dbfs < -14
