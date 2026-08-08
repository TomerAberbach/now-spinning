import numpy as np

from now_spinning.audio.levels import (
    SILENCE_FLOOR_DBFS,
    NoiseFloorTracker,
    band_rms_dbfs,
    rms_dbfs,
)

RATE = 44100


def _sine(hz: float, amplitude: int = 32767, seconds: float = 1.0) -> np.ndarray:
    t = np.linspace(0, seconds, int(RATE * seconds), endpoint=False)
    return (amplitude * np.sin(2 * np.pi * hz * t)).astype(np.int16)


def test_silence_returns_floor() -> None:
    assert rms_dbfs(np.zeros(1000, dtype=np.int16)) == SILENCE_FLOOR_DBFS


def test_empty_frame_returns_floor() -> None:
    assert rms_dbfs(np.zeros(0, dtype=np.int16)) == SILENCE_FLOOR_DBFS


def test_full_scale_sine_is_near_minus_three_dbfs() -> None:
    # A full-amplitude sine has RMS = 1/sqrt(2) ≈ -3.01 dBFS.
    t = np.linspace(0, 1, 44100, endpoint=False)
    sine = (32767 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
    assert -3.2 < rms_dbfs(sine) < -2.8


def test_half_scale_is_about_minus_nine_dbfs() -> None:
    # Half amplitude is ~6 dB quieter than full → ~-9 dBFS.
    t = np.linspace(0, 1, 44100, endpoint=False)
    sine = (16384 * np.sin(2 * np.pi * 1000 * t)).astype(np.int16)
    assert -9.5 < rms_dbfs(sine) < -8.5


def test_multichannel_is_flattened() -> None:
    mono = (10000 * np.ones(1000)).astype(np.int16)
    stereo = np.stack([mono, mono], axis=1)
    assert abs(rms_dbfs(mono) - rms_dbfs(stereo)) < 1e-6


def test_band_level_matches_plain_rms_inside_the_band() -> None:
    # A tone in the middle of the band loses nothing, so the band measurement
    # is directly comparable to a plain RMS reading.
    sine = _sine(1000)
    assert abs(band_rms_dbfs(sine, RATE) - rms_dbfs(sine)) < 0.1


def test_band_level_rejects_rumble_below_the_band() -> None:
    # Turntable rumble and warp live here and say nothing about playback.
    assert band_rms_dbfs(_sine(40), RATE) < -60.0


def test_band_level_rejects_hiss_above_the_band() -> None:
    assert band_rms_dbfs(_sine(12000), RATE) < -60.0


def test_rumble_hides_a_quiet_passage_from_plain_rms_but_not_the_band() -> None:
    # The Ghibli failure in miniature: pianissimo music 30 dB down, under
    # rumble loud enough that broadband reads it as though nothing changed.
    # Amplitudes stay clear of full scale: clipping their sum would splatter
    # harmonics across the band and the rumble would no longer be out of it.
    quiet_music = _sine(1000, amplitude=600)
    rumble = _sine(40, amplitude=20000)
    both = (quiet_music.astype(np.int32) + rumble).astype(np.int16)

    assert rms_dbfs(both) - rms_dbfs(rumble) < 1.0
    assert band_rms_dbfs(both, RATE) - band_rms_dbfs(quiet_music, RATE) < 1.0


def test_band_level_averages_channels() -> None:
    mono = _sine(1000)
    stereo = np.stack([mono, mono], axis=1)
    assert abs(band_rms_dbfs(mono, RATE) - band_rms_dbfs(stereo, RATE)) < 1e-6


def test_band_level_of_silence_returns_floor() -> None:
    assert band_rms_dbfs(np.zeros(1000, dtype=np.int16), RATE) == SILENCE_FLOOR_DBFS


def test_band_level_of_empty_frame_returns_floor() -> None:
    assert band_rms_dbfs(np.zeros(0, dtype=np.int16), RATE) == SILENCE_FLOOR_DBFS


def test_noise_floor_drops_quickly_to_quiet_minimum() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0, attack=0.5)
    tracker.update(-60.0)
    # First quiet level initializes the floor exactly.
    assert tracker.floor_dbfs == -60.0
    tracker.update(-70.0)
    # A lower quiet level pulls the floor down fast (attack).
    assert -70.0 < tracker.floor_dbfs < -60.0


def test_noise_floor_ignores_music() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(-60.0)
    before = tracker.floor_dbfs
    tracker.update(-10.0)  # music, above the quiet threshold
    assert tracker.floor_dbfs == before


def test_noise_floor_rises_only_slowly() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0, attack=0.5, decay=0.001)
    tracker.update(-80.0)
    tracker.update(-50.0)  # still quiet, but higher than the floor
    # Decay is tiny, so the floor barely moves up.
    assert tracker.floor_dbfs < -79.0


def test_floor_unlearned_until_a_quiet_frame_is_seen() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    assert not tracker.learned
    tracker.update(-60.0)
    assert tracker.learned


def test_seeded_floor_is_learned_and_decays_from_where_it_was_seeded() -> None:
    tracker = NoiseFloorTracker.learned_at(-95.0, max_quiet_dbfs=-45.0)

    assert tracker.learned
    assert tracker.floor_dbfs == -95.0
    # A quieter level after the seed is a new minimum, not the first reading.
    tracker.update(-99.0)
    assert -99.0 < tracker.floor_dbfs < -95.0


def test_floor_stays_unlearned_on_digitally_dead_input() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    # Digital zero reports the silence sentinel, not a measured floor.
    tracker.update(SILENCE_FLOOR_DBFS)
    assert not tracker.learned


def test_floor_learns_once_real_noise_follows_digital_silence() -> None:
    tracker = NoiseFloorTracker(max_quiet_dbfs=-45.0)
    tracker.update(SILENCE_FLOOR_DBFS)
    tracker.update(-90.0)
    assert tracker.learned


def test_band_level_follows_the_band_it_is_given_for_one_frame_length() -> None:
    # The window and band mask are cached per (length, rate, band); a cache
    # that missed part of that key would report the same level for both.
    sine = _sine(1000)

    in_band = band_rms_dbfs(sine, RATE, band=(300.0, 5000.0))
    out_of_band = band_rms_dbfs(sine, RATE, band=(5000.0, 15000.0))

    assert in_band > -10.0
    assert out_of_band < -60.0


def test_band_level_follows_the_sample_rate_it_is_given() -> None:
    # Reading a 44.1 kHz tone as if it were 8 kHz moves it out of the band.
    sine = _sine(1000)

    assert band_rms_dbfs(sine, RATE) > -10.0
    assert band_rms_dbfs(sine, 8000) < -10.0


def test_repeated_measurements_of_a_frame_agree() -> None:
    sine = _sine(1000)

    assert band_rms_dbfs(sine, RATE) == band_rms_dbfs(sine, RATE)
