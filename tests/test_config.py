from pathlib import Path

import pytest
from pydantic import ValidationError

from now_spinning.config import (
    AudioConfig,
    Config,
    DiscogsConfig,
    FactsConfig,
    HistoryConfig,
    HomeConfig,
    IdentifyConfig,
    SuggestionsConfig,
    TurntableConfig,
    WebhookConfig,
    load_config,
)


def test_defaults_are_valid() -> None:
    Config()


def _optional_features() -> list[str]:
    config = Config()
    return [
        name
        for name in Config.model_fields
        if hasattr(getattr(config, name), "enabled")
    ]


@pytest.mark.parametrize("section", _optional_features())
def test_optional_features_default_off(section: str) -> None:
    assert getattr(Config(), section).enabled is False


def test_an_enabled_webhook_must_say_where_to_post() -> None:
    with pytest.raises(ValidationError):
        WebhookConfig(enabled=True)


def test_suggesting_what_to_play_next_needs_a_history_to_rank_on() -> None:
    with pytest.raises(ValidationError):
        Config(
            suggestions=SuggestionsConfig(enabled=True),
            history=HistoryConfig(enabled=False),
        )


def test_telling_facts_needs_a_history_to_rank_on() -> None:
    with pytest.raises(ValidationError):
        Config(facts=FactsConfig(enabled=True), history=HistoryConfig(enabled=False))


def test_a_history_without_suggestions_is_an_ordinary_config() -> None:
    Config(history=HistoryConfig(enabled=True))


def test_music_bound_must_be_louder_than_quiet() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(min_music_dbfs=-60.0, max_quiet_dbfs=-55.0)


def test_silence_windows_must_escalate() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(min_run_out_silence_s=10.0, min_idle_silence_s=8.0)
    with pytest.raises(ValidationError):
        TurntableConfig(max_gap_silence_s=7.0, min_run_out_silence_s=6.0)


def test_playing_must_be_given_more_patience_than_bare_signal() -> None:
    with pytest.raises(ValidationError):
        TurntableConfig(max_needle_down_s=60.0, max_playing_s=45.0)


def test_collection_confidence_bar_cannot_exceed_the_strict_bar() -> None:
    with pytest.raises(ValidationError):
        IdentifyConfig(min_confidence=50.0, min_confidence_in_collection=60.0)


def test_a_max_clip_shorter_than_the_min_clip_is_rejected() -> None:
    with pytest.raises(ValidationError):
        AudioConfig(min_clip_s=12.0, max_clip_s=10.0)


def test_a_misspelled_section_is_refused(tmp_path: Path) -> None:
    path = install_at(tmp_path, "[jounal]\nenabled = true\n")

    with pytest.raises(ValidationError):
        load_config(path)


def test_a_misspelled_key_is_refused(tmp_path: Path) -> None:
    path = install_at(tmp_path, "[turntable]\nmin_music_db = -40\n")

    with pytest.raises(ValidationError):
        load_config(path)


def test_secrets_in_the_config_are_refused(tmp_path: Path) -> None:
    path = install_at(tmp_path, '[secrets]\ndiscogs_token = "token"\n')

    with pytest.raises(ValueError, match=r"\.env"):
        load_config(path)


def test_a_wrong_config_is_refused_without_repeating_the_secrets(
    tmp_path: Path,
) -> None:
    path = install_at(tmp_path, "[facts]\nenabled = true\n")
    (tmp_path / ".env").write_text("DISCOGS_TOKEN=hunter2\n", encoding="utf-8")

    with pytest.raises(ValidationError) as refused:
        load_config(path)

    assert "hunter2" not in str(refused.value)


def test_settings_out_of_their_range_are_refused() -> None:
    with pytest.raises(ValidationError):
        IdentifyConfig(timeout_s=0)
    with pytest.raises(ValidationError):
        DiscogsConfig(cache_ttl_hours=0)
    with pytest.raises(ValidationError):
        DiscogsConfig(min_title_similarity=1.5)


def test_a_relative_path_lands_beside_the_config(tmp_path: Path) -> None:
    path = install_at(tmp_path, '[journal]\ndir = "journals"\n')

    config = load_config(path)

    assert config.journal.dir == tmp_path / "journals"


def test_an_absolute_path_is_left_where_it_points(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere" / "cache"
    path = install_at(tmp_path, f'cache_dir = "{elsewhere}"\n')

    config = load_config(path)

    assert config.cache_dir == elsewhere


def test_secrets_come_from_the_env_beside_the_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DISCOGS_TOKEN", raising=False)
    install_at(tmp_path, env="DISCOGS_TOKEN=beside-another-config\n")
    path = install_at(tmp_path / "away", env="DISCOGS_TOKEN=the-one-that-applies\n")

    config = load_config(path)

    assert config.secrets.discogs_token == "the-one-that-applies"


def test_the_working_directory_is_not_where_the_install_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DISCOGS_TOKEN", raising=False)
    install_at(tmp_path, env="DISCOGS_TOKEN=the-one-that-applies\n")
    started_from = tmp_path / "started_from"
    install_at(started_from, env="DISCOGS_TOKEN=not-this-one\n")
    monkeypatch.chdir(started_from)

    config = load_config(tmp_path / "config.toml")

    assert config.cache_dir == tmp_path / "cache"
    assert config.secrets.discogs_token == "the-one-that-applies"


def test_the_environment_still_wins_over_the_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = install_at(tmp_path, env="DISCOGS_TOKEN=from-the-file\n")
    monkeypatch.setenv("DISCOGS_TOKEN", "from-the-environment")

    assert load_config(path).secrets.discogs_token == "from-the-environment"


def install_at(directory: Path, config: str = "", env: str = "") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.toml"
    path.write_text(config, encoding="utf-8")
    (directory / ".env").write_text(env, encoding="utf-8")
    return path


def test_a_missing_config_says_how_to_write_one(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="init"):
        load_config(tmp_path / "absent.toml")


def test_home_needs_both_coordinates() -> None:
    with pytest.raises(ValidationError):
        HomeConfig(latitude=52.3676)
