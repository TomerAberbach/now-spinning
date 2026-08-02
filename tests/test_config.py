"""Config validation: cross-field invariants that would break detection."""

import pytest
from pydantic import ValidationError

from record_keeper.config import (
    AudioConfig,
    DiscogsConfig,
    EinkConfig,
    IdentifyConfig,
    JournalConfig,
    TurntableConfig,
    WebhookConfig,
)


def test_defaults_are_valid() -> None:
    TurntableConfig()
    IdentifyConfig()
    AudioConfig()
    WebhookConfig()
    EinkConfig()
    JournalConfig()


def test_optional_features_default_off() -> None:
    assert not WebhookConfig().enabled
    assert not EinkConfig().enabled
    assert not JournalConfig().enabled


def test_an_enabled_webhook_must_say_where_to_post() -> None:
    with pytest.raises(ValidationError):
        WebhookConfig(enabled=True)


def test_legacy_username_key_folds_into_usernames() -> None:
    config = DiscogsConfig(username="tomer")

    assert config.usernames == ["tomer"]


def test_legacy_username_key_does_not_duplicate_a_listed_collection() -> None:
    config = DiscogsConfig(username="tomer", usernames=["tomer", "partner"])

    assert config.usernames == ["tomer", "partner"]


def test_music_threshold_must_be_louder_than_silence() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(music_threshold_dbfs=-60.0, silence_threshold_dbfs=-55.0)


def test_quiet_windows_must_escalate() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(run_out_min_silence_s=10.0, idle_confirm_silence_s=8.0)
    with pytest.raises(ValidationError):
        TurntableConfig(gap_max_silence_s=7.0, run_out_min_silence_s=6.0)


def test_playing_must_be_given_more_patience_than_bare_signal() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(needle_down_timeout_s=60.0, playing_timeout_s=45.0)


def test_collection_score_bar_cannot_exceed_the_strict_bar() -> None:
    with pytest.raises(ValidationError):
        IdentifyConfig(min_score=50.0, min_score_in_collection=60.0)


def test_ring_must_hold_a_full_sample() -> None:
    with pytest.raises(ValidationError):
        AudioConfig(sample_s=12.0, ring_s=10.0)
