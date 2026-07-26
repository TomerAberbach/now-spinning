import numpy as np

from record_keeper.audio.levels import (
    SILENCE_FLOOR_DBFS,
    NoiseFloorTracker,
    rms_dbfs,
)


def test_silence_returns_floor():
    assert rms_dbfs(np.zeros(1000, dtype=np.int16)) == SILENCE_FLOOR_DBFS


def test_empty_frame_returns_floor():
    assert rms_dbfs(np.zeros(0, dtype=np.int16)) == SILENCE_FLOOR_DBFS


def test_full_scale_sine_is_near_minus_three_dbfs():
    # A full-amplitude sine has RMS = 1/sqrt(2) ≈ -3.01 dBFS.
    t = np.linspace(0, 1, 44100, endpoint=False)
    sine = (32767 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
    assert -3.2 < rms_dbfs(sine) < -2.8


def test_half_scale_is_about_minus_nine_dbfs():
    # Half amplitude is ~6 dB quieter than full → ~-9 dBFS.
    t = np.linspace(0, 1, 44100, endpoint=False)
    sine = (16384 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
    assert -9.5 < rms_dbfs(sine) < -8.5


def test_multichannel_is_flattened():
    mono = (10000 * np.ones(1000)).astype(np.int16)
    stereo = np.stack([mono, mono], axis=1)
    assert abs(rms_dbfs(mono) - rms_dbfs(stereo)) < 1e-6


def test_noise_floor_drops_quickly_to_quiet_minimum():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0, attack=0.5)
    tracker.update(-60.0)
    # First quiet sample initializes the floor exactly.
    assert tracker.floor_dbfs == -60.0
    tracker.update(-70.0)
    # A lower quiet level pulls the floor down fast (attack).
    assert -70.0 < tracker.floor_dbfs < -60.0


def test_noise_floor_ignores_music():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0)
    tracker.update(-60.0)
    before = tracker.floor_dbfs
    tracker.update(-10.0)  # music, above the quiet threshold
    assert tracker.floor_dbfs == before


def test_noise_floor_rises_only_slowly():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0, attack=0.5, decay=0.001)
    tracker.update(-80.0)
    tracker.update(-50.0)  # still quiet, but higher than the floor
    # Decay is tiny, so the floor barely moves up.
    assert tracker.floor_dbfs < -79.0


def test_floor_unlearned_until_a_quiet_frame_is_seen():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0)
    assert not tracker.learned
    tracker.update(-60.0)
    assert tracker.learned


def test_floor_stays_unlearned_on_digitally_dead_input():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0)
    # Digital zero reports the silence sentinel, not a measured floor.
    tracker.update(SILENCE_FLOOR_DBFS)
    assert not tracker.learned


def test_floor_learns_once_real_noise_follows_digital_silence():
    tracker = NoiseFloorTracker(quiet_threshold_dbfs=-45.0)
    tracker.update(SILENCE_FLOOR_DBFS)
    tracker.update(-90.0)
    assert tracker.learned
