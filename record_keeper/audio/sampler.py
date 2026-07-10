"""Assemble a mono 16-bit WAV clip from a source for ACRCloud identification."""

from __future__ import annotations

import io
import wave

import numpy as np

# ACRCloud's default fingerprint window is ~10-12s; keep clips small.
_ACR_SAMPLERATE = 8_000  # ACR fingerprints low-rate audio; downsample to save bytes


def downmix_mono(frame: np.ndarray) -> np.ndarray:
    """Average channels into a single int16 mono column."""
    if frame.ndim == 1:
        return frame.astype(np.int16)
    return np.round(frame.astype(np.float64).mean(axis=1)).astype(np.int16)


def resample_int16(frame: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Linearly resample a mono int16 signal. Adequate for fingerprinting."""
    if src_rate == dst_rate or frame.size == 0:
        return frame.astype(np.int16)
    duration = frame.shape[0] / src_rate
    dst_len = int(duration * dst_rate)
    if dst_len <= 0:
        return np.zeros(0, dtype=np.int16)
    src_idx = np.linspace(0, frame.shape[0] - 1, dst_len)
    resampled = np.interp(src_idx, np.arange(frame.shape[0]), frame.astype(np.float64))
    return np.round(resampled).astype(np.int16)


def pcm_to_wav_bytes(mono: np.ndarray, sample_rate: int) -> bytes:
    """Encode a mono int16 array as a WAV container."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(mono.astype("<i2").tobytes())
    return buffer.getvalue()


def build_sample(
    source,
    *,
    seconds: float,
    target_rate: int = _ACR_SAMPLERATE,
) -> bytes:
    """Pull the latest ``seconds`` of audio and return a mono WAV clip.

    ``source`` is any :class:`~record_keeper.audio.capture.AudioSource`.
    """
    frame = source.read_seconds(seconds)
    mono = downmix_mono(frame)
    mono = resample_int16(mono, source.sample_rate, target_rate)
    return pcm_to_wav_bytes(mono, target_rate)
