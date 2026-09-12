from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from . import Pcm
from .capture import AudioSource

_FULL_SCALE = 32768.0
_INT16_MIN = -32768
_INT16_MAX = 32767
# One LSB, the quietest level int16 represents. Reported instead of negative
# infinity, which no JSON reader takes.
_QUIETEST_DBFS = -90.3

# Fingerprinting works from low-rate audio, and the clip goes over the network.
_FINGERPRINT_SAMPLERATE = 8_000

# The cutoff sits under the destination Nyquist to give the filter a transition
# band, and the taps make that band narrow enough for the stopband to begin
# before Nyquist.
_ANTIALIAS_CUTOFF_FRACTION = 0.42
_ANTIALIAS_TAPS = 301


def downmix_mono(frame: NDArray[Any]) -> Pcm:
    if frame.ndim == 1:
        return frame.astype(np.int16)
    mono: NDArray[np.float64] = frame.astype(np.float64).mean(axis=1)
    return np.round(mono).astype(np.int16)


def lowpass(
    mono: NDArray[Any], sample_rate: int, cutoff_hz: float
) -> NDArray[np.float64]:
    taps = np.arange(_ANTIALIAS_TAPS) - (_ANTIALIAS_TAPS - 1) / 2
    kernel = np.sinc(2 * cutoff_hz / sample_rate * taps) * np.hamming(_ANTIALIAS_TAPS)
    kernel /= kernel.sum()
    # Not mode="same": that returns the longer input, so a clip shorter than
    # the kernel would come back longer than it went in. The cast is for
    # numpy's stubs, which widen the result to complex.
    filtered = cast(
        "NDArray[np.float64]", np.convolve(mono.astype(np.float64), kernel, mode="full")
    )
    lead = (_ANTIALIAS_TAPS - 1) // 2
    return filtered[lead : lead + mono.shape[0]]


@dataclass(frozen=True)
class _Filtering:
    """``loss_db`` is the level the filter removed and ``above_cutoff_db`` the
    level that sat above its cutoff, both relative to the unfiltered signal."""

    loss_db: float
    above_cutoff_db: float


@dataclass(frozen=True)
class _Shaping:
    """``filtering`` is None where no filter ran."""

    filtering: _Filtering | None
    clamped: int


_NO_SHAPING = _Shaping(filtering=None, clamped=0)


def _resample(
    frame: NDArray[Any], src_rate: int, dst_rate: int
) -> tuple[Pcm, _Shaping]:
    if src_rate == dst_rate or frame.size == 0:
        return frame.astype(np.int16), _NO_SHAPING
    src_len: int = frame.shape[0]
    dst_len = int(src_len / src_rate * dst_rate)
    if dst_len <= 0:
        return np.zeros(0, dtype=np.int16), _NO_SHAPING
    signal = frame.astype(np.float64)
    filtering: _Filtering | None = None
    if dst_rate < src_rate:
        filtered = lowpass(signal, src_rate, _ANTIALIAS_CUTOFF_FRACTION * dst_rate)
        filtering = _filtering(signal, filtered)
        signal = filtered
    src_idx = np.linspace(0, src_len - 1, dst_len)
    resampled = np.interp(src_idx, np.arange(src_len), signal)
    # Half an LSB past full scale would have rounded to it anyway.
    clamped = int(
        np.count_nonzero(
            (resampled < _INT16_MIN - 0.5) | (resampled > _INT16_MAX + 0.5)
        )
    )
    return to_int16(resampled), _Shaping(filtering=filtering, clamped=clamped)


def to_int16(signal: NDArray[np.float64]) -> Pcm:
    """A float past the range cast to int16 wraps, flipping a peak's polarity."""
    return np.round(np.clip(signal, _INT16_MIN, _INT16_MAX)).astype(np.int16)


def _filtering(
    signal: NDArray[np.float64], filtered: NDArray[np.float64]
) -> _Filtering | None:
    """None for a silent signal, which has no level to be relative to."""
    whole = _rms_dbfs(signal)
    if whole <= _QUIETEST_DBFS:
        return None
    return _Filtering(
        loss_db=whole - _rms_dbfs(filtered),
        above_cutoff_db=_rms_dbfs(signal - filtered) - whole,
    )


def _rms_dbfs(signal: NDArray[np.float64]) -> float:
    if signal.size == 0:
        return _QUIETEST_DBFS
    return _dbfs(float(np.sqrt(np.mean(signal**2))))


def _dbfs(amplitude: float) -> float:
    if amplitude <= 0:
        return _QUIETEST_DBFS
    return max(_QUIETEST_DBFS, 20 * float(np.log10(amplitude / _FULL_SCALE)))


def pcm_to_wav_bytes(mono: Pcm, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(mono.astype("<i2").tobytes())
    return buffer.getvalue()


@dataclass(frozen=True)
class ClipMeasurement:
    """``rms_dbfs`` and ``peak_dbfs`` are of the clip as sent: everything above
    the filter's cutoff removed and everything below 300 Hz kept, so neither
    compares with the level trace. ``antialias_loss_db`` and
    ``above_cutoff_db`` are None where no filter ran."""

    rate: int
    samples: int
    channel_imbalance_db: float
    rms_dbfs: float
    peak_dbfs: float
    clamped: int
    antialias_loss_db: float | None
    above_cutoff_db: float | None


@dataclass(frozen=True)
class Clip:
    wav: bytes
    measurement: ClipMeasurement


def build_clip(
    source: AudioSource,
    *,
    seconds: float,
    target_rate: int = _FINGERPRINT_SAMPLERATE,
) -> Clip:
    frame = source.read_seconds(seconds)
    mono = downmix_mono(frame)
    pcm, shaping = _resample(mono, source.sample_rate, target_rate)
    return Clip(
        wav=pcm_to_wav_bytes(pcm, target_rate),
        measurement=_measure(pcm, target_rate, shaping, _imbalance(frame)),
    )


def _imbalance(frame: NDArray[Any]) -> float:
    if frame.ndim == 1 or frame.shape[1] < 2:
        return 0.0
    levels = [
        _rms_dbfs(frame[:, channel].astype(np.float64))
        for channel in range(frame.shape[1])
    ]
    return _tenths(max(levels) - min(levels))


def _measure(
    pcm: Pcm, rate: int, shaping: _Shaping, imbalance: float
) -> ClipMeasurement:
    signal = pcm.astype(np.float64)
    peak = float(np.max(np.abs(signal))) if signal.size else 0.0
    return ClipMeasurement(
        rate=rate,
        samples=int(pcm.shape[0]),
        channel_imbalance_db=imbalance,
        rms_dbfs=_tenths(_rms_dbfs(signal)),
        peak_dbfs=_tenths(_dbfs(peak)),
        clamped=shaping.clamped,
        antialias_loss_db=(
            None if shaping.filtering is None else _tenths(shaping.filtering.loss_db)
        ),
        above_cutoff_db=(
            None
            if shaping.filtering is None
            else _tenths(shaping.filtering.above_cutoff_db)
        ),
    )


def _tenths(value: float) -> float:
    # Adding 0.0 turns a negative zero into zero.
    return round(value, 1) + 0.0
