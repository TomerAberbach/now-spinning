"""Assemble a mono 16-bit WAV clip from a source for identification.

Every clip is measured on its way out. A fingerprint that misses says nothing
about why, so the numbers that would distinguish a record the identifier has
never indexed from a clip this module damaged travel with the clip: how long
it is, how loud, how much of it the anti-alias filter removed, and how much of
it had to be clamped to fit int16.
"""

from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from . import Pcm
from .capture import AudioSource

# Full scale for int16 samples, and the quietest level int16 represents: one
# LSB. A silent clip measures as that rather than as negative infinity, which
# no JSON reader takes.
_FULL_SCALE = 32768.0
_INT16_MIN = -32768
_INT16_MAX = 32767
_QUIETEST_DBFS = -90.3

# A fingerprint window is ~10-12s; keep clips small.
# Fingerprinting works off low-rate audio; downsample to save bytes.
_FINGERPRINT_SAMPLERATE = 8_000

# Anti-aliasing for the downsample. Cutoff sits below the destination Nyquist
# to leave the filter a transition band; the taps buy a narrow enough one that
# the stopband starts before Nyquist. Vinyl's high end is broadband surface
# noise, so without this filter it folds down at nearly full amplitude and
# lands on top of the music being fingerprinted.
_ANTIALIAS_CUTOFF_FRACTION = 0.42
_ANTIALIAS_TAPS = 301


def downmix_mono(frame: NDArray[Any]) -> Pcm:
    """Average channels into a single int16 mono column."""
    if frame.ndim == 1:
        return frame.astype(np.int16)
    mono: NDArray[np.float64] = frame.astype(np.float64).mean(axis=1)
    return np.round(mono).astype(np.int16)


def lowpass(
    mono: NDArray[Any], sample_rate: int, cutoff_hz: float
) -> NDArray[np.float64]:
    """Filter a mono signal through a windowed-sinc FIR lowpass.

    Returns float; the kernel is symmetric and centred, so the output stays
    time-aligned with the input.
    """
    taps = np.arange(_ANTIALIAS_TAPS) - (_ANTIALIAS_TAPS - 1) / 2
    kernel = np.sinc(2 * cutoff_hz / sample_rate * taps) * np.hamming(_ANTIALIAS_TAPS)
    kernel /= kernel.sum()
    # Slice the full convolution rather than asking for "same": that mode
    # returns the longer of the two inputs, so a clip shorter than the kernel
    # would come back longer than it went in.
    # numpy's stubs widen convolve's result to complex; both inputs here are
    # real, so the output is too.
    filtered = cast(
        "NDArray[np.float64]", np.convolve(mono.astype(np.float64), kernel, mode="full")
    )
    lead = (_ANTIALIAS_TAPS - 1) // 2
    return filtered[lead : lead + mono.shape[0]]


def resample_int16(frame: NDArray[Any], src_rate: int, dst_rate: int) -> Pcm:
    """Resample a mono int16 signal. Adequate for fingerprinting."""
    return _resample(frame, src_rate, dst_rate)[0]


@dataclass(frozen=True)
class _Filtering:
    """What the anti-alias filter did to a signal, in dB.

    ``loss_db`` is the level it removed and ``above_cutoff_db`` the level that
    sat above the cutoff, relative to the unfiltered signal. Both are needed
    to tell a filter working on a bright record from a filter not running: a
    loss near zero beside a high ``above_cutoff_db`` is the second, and one
    number cannot separate them.
    """

    loss_db: float
    above_cutoff_db: float


@dataclass(frozen=True)
class _Shaping:
    """What the downsample did: what the filter removed, and how many samples
    it pushed past what int16 holds.

    ``filtering`` is None where no filter ran, which a source already at the
    fingerprint rate takes. Reporting a clean run there would read as the
    filter's own tell for a band-limited clip, and an audit could not tell it
    from a filter that was skipped.
    """

    filtering: _Filtering | None
    clamped: int


_NO_SHAPING = _Shaping(filtering=None, clamped=0)


def _resample(
    frame: NDArray[Any], src_rate: int, dst_rate: int
) -> tuple[Pcm, _Shaping]:
    """Resample a mono int16 signal, and report what the filter removed.

    Downsampling filters first: linear interpolation alone barely attenuates
    anything above the destination Nyquist, so every high frequency in the
    source would fold back into the band as a full-strength ghost.
    """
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
    # What the clamp changed, which is not the same as what sat past full
    # scale: 32767.3 is clipped to 32767 and would have rounded there anyway.
    clamped = int(
        np.count_nonzero(
            (resampled < _INT16_MIN - 0.5) | (resampled > _INT16_MAX + 0.5)
        )
    )
    return to_int16(resampled), _Shaping(filtering=filtering, clamped=clamped)


def to_int16(signal: NDArray[np.float64]) -> Pcm:
    """Round a float signal to int16, clamping what will not fit.

    The filter's ringing overshoots a signal already near full scale, and an
    out-of-range float cast to int16 wraps: a 38552 peak came back as -26984,
    which is a full-scale polarity flip in the middle of the clip being
    fingerprinted. Clamping costs the peak its shape and keeps its sign.
    """
    return np.round(np.clip(signal, _INT16_MIN, _INT16_MAX)).astype(np.int16)


def _filtering(
    signal: NDArray[np.float64], filtered: NDArray[np.float64]
) -> _Filtering | None:
    """What the filter removed, and None where there was nothing to remove.

    A silent clip has no level for either number to be relative to, and
    zeroes there would read as a filter that ran over a band-limited clip.
    """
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
    """An int16 amplitude in dBFS, floored at what int16 can represent."""
    if amplitude <= 0:
        return _QUIETEST_DBFS
    return max(_QUIETEST_DBFS, 20 * float(np.log10(amplitude / _FULL_SCALE)))


def pcm_to_wav_bytes(mono: Pcm, sample_rate: int) -> bytes:
    """Encode a mono int16 array as a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(mono.astype("<i2").tobytes())
    return buffer.getvalue()


@dataclass(frozen=True)
class ClipMeasurement:
    """What the clip handed to the identifier measures.

    Taken after every step that shaped it, so each answers for one of them:
    ``samples`` and ``rate`` for how much audio the ring held,
    ``channel_imbalance_db`` for the downmix, ``clamped`` for the int16 cast,
    and the filtering for the downsample.

    ``rms_dbfs`` and ``peak_dbfs`` are of the clip as sent, after all of them,
    which is the only level the identifier is working from. That band is
    neither the trace's nor the whole spectrum: the filter has taken
    everything above its cutoff, and everything below 300 Hz is still there,
    so a warped record reads loud here while its music is quiet. Don't
    subtract one from the other. What the filter removed is
    ``antialias_loss_db``, and the downmix's own level is this plus that.
    """

    rate: int
    samples: int
    channel_imbalance_db: float
    rms_dbfs: float
    peak_dbfs: float
    clamped: int
    # Absent where no filter ran, which a source already at the fingerprint
    # rate takes.
    antialias_loss_db: float | None
    above_cutoff_db: float | None


@dataclass(frozen=True)
class Clip:
    """A clip and what it measures."""

    wav: bytes
    measurement: ClipMeasurement


def build_clip(
    source: AudioSource,
    *,
    seconds: float,
    target_rate: int = _FINGERPRINT_SAMPLERATE,
) -> Clip:
    """Pull the latest ``seconds`` of audio and return a mono WAV clip.

    ``source`` is any :class:`~now_spinning.audio.capture.AudioSource`.
    """
    frame = source.read_seconds(seconds)
    mono = downmix_mono(frame)
    pcm, shaping = _resample(mono, source.sample_rate, target_rate)
    return Clip(
        wav=pcm_to_wav_bytes(pcm, target_rate),
        measurement=_measure(pcm, target_rate, shaping, _imbalance(frame)),
    )


def _imbalance(frame: NDArray[Any]) -> float:
    """How far apart the channels are in dB, and 0.0 for one channel.

    The downmix averages them, so a cartridge channel out, an unplugged lead
    or a broken solder joint arrives as music 6 dB down rather than as a
    fault, and nothing else the clip measures separates that from a quiet
    passage.
    """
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
    """``value`` to a tenth of a dB, and never as negative zero, which a peak
    a fraction under full scale rounds to and a reader has to squint at."""
    return round(value, 1) + 0.0
