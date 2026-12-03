from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from .levels import dbfs
from .pcm import Pcm
from .source import AudioSource


@dataclass(frozen=True)
class ClipMeasurement:
    rate: int
    """The sample rate of the clip as sent, in Hz."""
    samples: int
    """The clip's length in mono samples at `rate`."""
    channel_imbalance_db: float
    """The level of the source's loudest channel minus its quietest, before the downmix.
    0 for a mono source."""
    rms_dbfs: float
    """The RMS level of the clip as sent, with everything above the anti-alias filter's
    cutoff removed and everything below 300 Hz kept, so its band differs from the
    level trace's."""
    peak_dbfs: float
    """The peak level, over the same signal as `rms_dbfs`."""
    clamped: int
    """Samples the resampling pushed past int16 full scale, clamped to it."""
    antialias_loss_db: float | None
    """The level the anti-alias filter removed, relative to the unfiltered signal. None
    where no filter ran or the signal was at or below one LSB."""
    above_cutoff_db: float | None
    """The level above the filter's cutoff, relative to the unfiltered signal. None
    under the same conditions as `antialias_loss_db`."""


@dataclass(frozen=True)
class UnmixedClip:
    """A clip as the source delivered it, before the downmix."""

    pcm: Pcm
    sample_rate: int


@dataclass(frozen=True)
class Clip:
    wav: bytes
    measurement: ClipMeasurement


_FINGERPRINT_SAMPLERATE = 8_000
"""The identifier's fingerprinting library takes 8 kHz mono audio, so a higher rate or a
second channel adds nothing a fingerprint uses. At 8 kHz mono a 20 s clip is 320 KB,
where the source's 44.1 kHz stereo would be 3.5 MB."""


def read_clip(source: AudioSource, *, seconds: float) -> UnmixedClip:
    return UnmixedClip(source.read_seconds(seconds), source.sample_rate)


def build_clip(unmixed_clip: UnmixedClip, *, stretch: float = 1.0) -> Clip:
    """``stretch`` is how many times longer the clip plays than the audio it was
    made from, so 1.005 slows it by 0.5%, lowering its pitch with it."""
    pcm = unmixed_clip.pcm
    mono = downmix_mono(pcm)
    resampled, shaping = _resample(
        mono, unmixed_clip.sample_rate, _FINGERPRINT_SAMPLERATE, stretch
    )
    return Clip(
        wav=pcm_to_wav_bytes(resampled, _FINGERPRINT_SAMPLERATE),
        measurement=_measure(
            resampled, _FINGERPRINT_SAMPLERATE, shaping, _imbalance(pcm)
        ),
    )


def downmix_mono(pcm: NDArray[Any]) -> Pcm:
    if pcm.ndim == 1:
        return pcm.astype(np.int16)
    mono: NDArray[np.float64] = pcm.astype(np.float64).mean(axis=1)
    return np.round(mono).astype(np.int16)


@dataclass(frozen=True)
class _Filtering:
    loss_db: float
    """The level the filter removed, relative to the unfiltered signal."""
    above_cutoff_db: float
    """The level above the filter's cutoff, relative to the unfiltered signal."""


@dataclass(frozen=True)
class _Shaping:
    filtering: _Filtering | None
    """None where no filter ran."""
    clamped: int


def _resample(
    pcm: NDArray[Any], src_rate: int, dst_rate: int, stretch: float
) -> tuple[Pcm, _Shaping]:
    if (src_rate == dst_rate and stretch == 1.0) or pcm.size == 0:
        return pcm.astype(np.int16), _NO_SHAPING
    src_len: int = pcm.shape[0]
    dst_len = round(src_len / src_rate * dst_rate * stretch)
    if dst_len <= 0:
        return np.zeros(0, dtype=np.int16), _NO_SHAPING
    signal = pcm.astype(np.float64)
    filtering: _Filtering | None = None
    if dst_rate < src_rate:
        filtered = lowpass(signal, src_rate, _ANTIALIAS_CUTOFF_FRACTION * dst_rate)
        filtering = _filtering(signal, filtered)
        signal = filtered
    src_idx = np.linspace(0, src_len - 1, dst_len)
    resampled = np.interp(src_idx, np.arange(src_len), signal)
    # A sample within half an LSB past full scale rounds to full scale without
    # clamping, so it isn't counted.
    clamped = int(
        np.count_nonzero(
            (resampled < _INT16_MIN - 0.5) | (resampled > _INT16_MAX + 0.5)
        )
    )
    return to_int16(resampled), _Shaping(filtering=filtering, clamped=clamped)


_NO_SHAPING = _Shaping(filtering=None, clamped=0)


def lowpass(
    mono: NDArray[Any], sample_rate: int, cutoff_hz: float
) -> NDArray[np.float64]:
    taps = np.arange(_ANTIALIAS_TAPS) - (_ANTIALIAS_TAPS - 1) / 2
    kernel = np.sinc(2 * cutoff_hz / sample_rate * taps) * np.hamming(_ANTIALIAS_TAPS)
    kernel /= kernel.sum()
    # Not mode="same", which returns the length of the longer input and so
    # lengthens a clip shorter than the kernel. The cast narrows the result,
    # which numpy's stubs widen to complex.
    filtered = cast(
        "NDArray[np.float64]", np.convolve(mono.astype(np.float64), kernel, mode="full")
    )
    lead = (_ANTIALIAS_TAPS - 1) // 2
    return filtered[lead : lead + mono.shape[0]]


_ANTIALIAS_TAPS = 301

_ANTIALIAS_CUTOFF_FRACTION = 0.42
"""The cutoff is below the destination Nyquist to leave the filter a transition band.
The taps make that band narrow enough for the stopband to begin before Nyquist."""


def _filtering(
    signal: NDArray[np.float64], filtered: NDArray[np.float64]
) -> _Filtering | None:
    """None for a signal at or below one LSB, which has no level to measure
    against."""
    whole = _rms_dbfs(signal)
    if whole <= _QUIETEST_DBFS:
        return None
    return _Filtering(
        loss_db=whole - _rms_dbfs(filtered),
        above_cutoff_db=_rms_dbfs(signal - filtered) - whole,
    )


def to_int16(signal: NDArray[np.float64]) -> Pcm:
    """A float past the range cast to int16 wraps, flipping a peak's polarity."""
    return np.round(np.clip(signal, _INT16_MIN, _INT16_MAX)).astype(np.int16)


_INT16_MIN = -32768
_INT16_MAX = 32767


def pcm_to_wav_bytes(pcm: Pcm, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1 if pcm.ndim == 1 else pcm.shape[1])
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm.astype("<i2").tobytes())
    return buffer.getvalue()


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


def _imbalance(pcm: NDArray[Any]) -> float:
    if pcm.ndim == 1 or pcm.shape[1] < 2:
        return 0.0
    levels = [
        _rms_dbfs(pcm[:, channel].astype(np.float64)) for channel in range(pcm.shape[1])
    ]
    return _tenths(max(levels) - min(levels))


def _rms_dbfs(signal: NDArray[np.float64]) -> float:
    if signal.size == 0:
        return _QUIETEST_DBFS
    return _dbfs(float(np.sqrt(np.mean(signal**2))))


def _dbfs(amplitude: float) -> float:
    return max(_QUIETEST_DBFS, dbfs(amplitude))


_QUIETEST_DBFS = -90.3
"""One LSB, the quietest level int16 represents. A measurement reports it in place of
negative infinity, which JSON lacks."""


def _tenths(value: float) -> float:
    # Adding 0.0 turns a negative zero into zero.
    return round(value, 1) + 0.0
