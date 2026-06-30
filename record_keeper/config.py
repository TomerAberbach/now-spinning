"""Configuration loading and validation.

Non-secret settings live in ``config.toml`` (sections ``[audio]``, ``[acr]``,
``[discogs]``, ``[webhook]``, ``[state]``). Secrets come from the environment or
``.env`` (``ACR_ACCESS_KEY``, ``ACR_ACCESS_SECRET``, ``ACR_HOST``,
``DISCOGS_TOKEN``). Everything is validated up front so a misconfigured Pi fails
loudly at startup instead of silently mis-detecting playback.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AudioConfig(BaseModel):
    device: str | None = Field(
        default=None,
        description="Input device name substring to match, or None for the default.",
    )
    samplerate: int = Field(default=44_100, gt=0)
    channels: int = Field(default=2, gt=0)
    block_ms: int = Field(default=100, gt=0)  # analysis frame pulled from the ring
    sample_seconds: float = Field(default=12.0, gt=0)  # clip length handed to ACRCloud
    ring_seconds: float = 20.0  # ring buffer capacity (must exceed sample_seconds)

    @field_validator("ring_seconds")
    @classmethod
    def ring_must_hold_a_sample(cls, value: float, info) -> float:
        sample = info.data.get("sample_seconds", 0.0)
        if value < sample:
            raise ValueError("ring_seconds must be >= sample_seconds")
        return value


class StateConfig(BaseModel):
    # Level thresholds in dBFS (negative; closer to 0 is louder).
    silence_threshold_dbfs: float = -55.0  # below this we call it "quiet"
    music_threshold_dbfs: float = -35.0  # above this we call it "music"
    noise_floor_margin_db: float = 6.0  # quiet-but-above-floor => surface noise

    # Timing windows, in seconds.
    needle_drop_debounce: float = 0.5
    silence_debounce: float = 0.5  # sustained quiet before a gap is declared
    inter_track_max_silence: float = 4.0
    run_out_min_silence: float = 6.0
    idle_confirm_silence: float = 8.0

    @field_validator("music_threshold_dbfs")
    @classmethod
    def music_above_silence(cls, value: float, info) -> float:
        silence = info.data.get("silence_threshold_dbfs")
        if silence is not None and value <= silence:
            raise ValueError(
                "music_threshold_dbfs must be greater (louder) than "
                "silence_threshold_dbfs"
            )
        return value


class AcrConfig(BaseModel):
    host: str = "identify-eu-west-1.acrcloud.com"
    timeout_s: float = 10.0
    min_score: float = 50.0  # ACR score (0-100) below which we re-identify


class DiscogsConfig(BaseModel):
    user_agent: str = "RecordKeeper/0.1 +https://github.com/you/record-keeper"
    username: str | None = None  # defaults to the token's own identity
    cache_path: Path = Path("discogs_cache.json")
    cache_ttl_hours: float = 24.0
    match_threshold: float = 0.7  # difflib ratio floor for a track match


class WebhookConfig(BaseModel):
    url: HttpUrl
    timeout_s: float = Field(default=5.0, gt=0)
    max_retries: int = Field(default=5, ge=1)  # at least one POST attempt
    backoff_base_s: float = Field(default=1.0, gt=0)


class Secrets(BaseSettings):
    """Secret values loaded from the environment / ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    acr_access_key: str = ""
    acr_access_secret: str = ""
    acr_host: str | None = None  # optional override of [acr].host
    discogs_token: str = ""


class Config(BaseModel):
    audio: AudioConfig = AudioConfig()
    acr: AcrConfig = AcrConfig()
    discogs: DiscogsConfig = DiscogsConfig()
    webhook: WebhookConfig
    state: StateConfig = StateConfig()
    secrets: Secrets = Field(default_factory=Secrets)


def load_config(
    config_path: str | Path = "config.toml",
    *,
    load_env: bool = True,
) -> Config:
    """Load and validate configuration from ``config.toml`` + environment.

    Raises ``FileNotFoundError`` if the TOML file is missing and
    ``pydantic.ValidationError`` on any invalid value.
    """
    if load_env:
        load_dotenv()

    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}. Copy config.example.toml to {path}."
        )

    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    secrets = Secrets()
    # An env-supplied ACR host overrides the TOML default when present.
    if secrets.acr_host:
        raw.setdefault("acr", {})["host"] = secrets.acr_host

    return Config(**raw, secrets=secrets)
