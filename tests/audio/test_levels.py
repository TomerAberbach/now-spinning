import numpy as np
import pytest

from now_spinning.audio.levels import (
    FULL_SCALE,
    LOWEST_LEVEL_DBFS,
    NoiseFloorTracker,
    band_rms_dbfs,
    dbfs,
)


def test_full_scale_sine_in_the_band_is_near_minus_three_dbfs() -> None:
    assert -3.2 < band_rms_dbfs(_sine(1000), RATE) < -2.8


def test_half_scale_is_about_minus_nine_dbfs() -> None:
    assert -9.5 < band_rms_dbfs(_sine(1000, amplitude=16384), RATE) < -8.5


def test_band_level_matches_plain_rms_inside_the_band() -> None:
    sine = _sine(1000)
    assert abs(band_rms_dbfs(sine, RATE) - _broadband_dbfs(sine)) < 0.1


def test_band_level_rejects_rumble_below_the_band() -> None:
    assert band_rms_dbfs(_sine(40), RATE) < -60.0


def test_band_level_rejects_hiss_above_the_band() -> None:
    assert band_rms_dbfs(_sine(12000), RATE) < -60.0


def test_rumble_hides_a_quiet_passage_from_plain_rms_but_not_the_band() -> None:
    # Summed, the two stay under full scale: clipping would put harmonics in
    # the band.
    quiet_music = _sine(1000, amplitude=600)
    rumble = _sine(40, amplitude=20000)
    both = (quiet_music.astype(np.int32) + rumble).astype(np.int16)

    assert _broadband_dbfs(both) - _broadband_dbfs(rumble) < 1.0
    assert band_rms_dbfs(both, RATE) - band_rms_dbfs(quiet_music, RATE) < 1.0


def _broadband_dbfs(pcm: np.ndarray) -> float:
    samples = pcm.reshape(-1).astype(np.float64) / 32768.0
    return 20.0 * float(np.log10(np.sqrt(np.mean(samples**2))))


def test_band_level_averages_channels() -> None:
    mono = _sine(1000)
    stereo = np.stack([mono, mono], axis=1)
    assert abs(band_rms_dbfs(mono, RATE) - band_rms_dbfs(stereo, RATE)) < 1e-6


def test_band_level_of_silence_returns_floor() -> None:
    assert band_rms_dbfs(np.zeros(1000, dtype=np.int16), RATE) == LOWEST_LEVEL_DBFS


def test_band_level_of_empty_pcm_returns_floor() -> None:
    assert band_rms_dbfs(np.zeros(0, dtype=np.int16), RATE) == LOWEST_LEVEL_DBFS


def test_noise_floor_drops_quickly_to_quiet_minimum() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0, attack=0.5)
    tracker.update(-60.0)
    assert tracker.floor_dbfs == -60.0
    tracker.update(-70.0)
    assert -70.0 < tracker.floor_dbfs < -60.0


def test_noise_floor_ignores_music() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(-60.0)
    before = tracker.floor_dbfs
    tracker.update(-10.0)
    assert tracker.floor_dbfs == before


def test_noise_floor_rises_only_slowly() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0, attack=0.5, decay=0.001)
    tracker.update(-80.0)
    tracker.update(-50.0)
    assert tracker.floor_dbfs < -79.0


def test_floor_unlearned_until_a_quiet_block_is_seen() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    assert not tracker.learned
    tracker.update(-60.0)
    assert tracker.learned


def test_seeded_floor_is_learned_and_decays_from_where_it_was_seeded() -> None:
    tracker = NoiseFloorTracker.learned_at(-95.0, max_quiet_dbfs=-45.0)

    assert tracker.learned
    assert tracker.floor_dbfs == -95.0
    tracker.update(-99.0)
    assert -99.0 < tracker.floor_dbfs < -95.0


def test_floor_stays_unlearned_on_digitally_dead_input() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(LOWEST_LEVEL_DBFS)
    assert not tracker.learned


def test_a_learned_floor_ignores_digital_zeros() -> None:
    tracker = NoiseFloorTracker.learned_at(-95.0, max_quiet_dbfs=-45.0)

    for _ in range(100):
        tracker.update(LOWEST_LEVEL_DBFS)

    assert tracker.floor_dbfs == -95.0


def test_floor_learns_once_real_noise_follows_digital_zeros() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(LOWEST_LEVEL_DBFS)
    tracker.update(-90.0)
    assert tracker.learned


def test_the_first_quiet_block_after_digital_zeros_is_adopted_as_the_floor() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(LOWEST_LEVEL_DBFS)

    tracker.update(-90.0)

    assert tracker.floor_dbfs == -90.0


@pytest.mark.parametrize(
    "amplitude,expected",
    [
        (FULL_SCALE, 0.0),
        (FULL_SCALE / 2, pytest.approx(-6.02, abs=0.01)),
        (0.0, LOWEST_LEVEL_DBFS),
    ],
    ids=["full scale", "half scale", "zero"],
)
def test_dbfs_is_measured_against_int16_full_scale(
    amplitude: float, expected: float
) -> None:
    assert dbfs(amplitude) == expected


def test_band_level_follows_the_band_it_is_given_for_one_block_length() -> None:
    sine = _sine(1000)

    in_band = band_rms_dbfs(sine, RATE, band=(300.0, 5000.0))
    out_of_band = band_rms_dbfs(sine, RATE, band=(5000.0, 15000.0))

    assert in_band > -10.0
    assert out_of_band < -60.0


def test_band_level_follows_the_sample_rate_it_is_given() -> None:
    sine = _sine(1000)

    assert band_rms_dbfs(sine, RATE) > -10.0
    assert band_rms_dbfs(sine, 8000) < -10.0


def test_repeated_measurements_of_a_block_agree() -> None:
    sine = _sine(1000)

    assert band_rms_dbfs(sine, RATE) == band_rms_dbfs(sine, RATE)


def _sine(hz: float, amplitude: int = 32767, seconds: float = 1.0) -> np.ndarray:
    t = np.linspace(0, seconds, int(RATE * seconds), endpoint=False)
    return (amplitude * np.sin(2 * np.pi * hz * t)).astype(np.int16)


RATE = 44100
