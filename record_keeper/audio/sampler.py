"""Assemble a mono 16-bit WAV clip from a source for identification."""

from __future__ import annotations

import io
import wave
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray

from . import Pcm
from .capture import AudioSource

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
    """Resample a mono int16 signal. Adequate for fingerprinting.

    Downsampling filters first: linear interpolation alone barely attenuates
    anything above the destination Nyquist, so every high frequency in the
    source would fold back into the band as a full-strength ghost.
    """
    if src_rate == dst_rate or frame.size == 0:
        return frame.astype(np.int16)
    src_len: int = frame.shape[0]
    dst_len = int(src_len / src_rate * dst_rate)
    if dst_len <= 0:
        return np.zeros(0, dtype=np.int16)
    signal = frame.astype(np.float64)
    if dst_rate < src_rate:
        signal = lowpass(signal, src_rate, _ANTIALIAS_CUTOFF_FRACTION * dst_rate)
    src_idx = np.linspace(0, src_len - 1, dst_len)
    resampled = np.interp(src_idx, np.arange(src_len), signal)
    return np.round(resampled).astype(np.int16)


def pcm_to_wav_bytes(mono: Pcm, sample_rate: int) -> bytes:
    """Encode a mono int16 array as a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(mono.astype("<i2").tobytes())
    return buffer.getvalue()


def build_sample(
    source: AudioSource,
    *,
    seconds: float,
    target_rate: int = _FINGERPRINT_SAMPLERATE,
) -> bytes:
    """Pull the latest ``seconds`` of audio and return a mono WAV clip.

    ``source`` is any :class:`~record_keeper.audio.capture.AudioSource`.
    """
    frame = source.read_seconds(seconds)
    mono = downmix_mono(frame)
    mono = resample_int16(mono, source.sample_rate, target_rate)
    return pcm_to_wav_bytes(mono, target_rate)
