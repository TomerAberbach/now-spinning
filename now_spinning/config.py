from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from .place import Place
from .units import Units


class _Strict(BaseModel):
    """Refuses a key it does not define, so a misspelled one fails the load
    rather than leaving the setting at its default."""

    # An error on the whole config would otherwise print the secrets in it.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class AudioConfig(_Strict):
    device: str | None = Field(
        default=None,
        description="Input device name substring to match, or None for the default.",
    )
    sample_rate: int = Field(default=44_100, gt=0)
    channels: int = Field(default=2, gt=0)
    block_ms: int = Field(default=100, gt=0)
    min_clip_s: float = Field(default=12.0, gt=0)
    max_clip_s: float = Field(default=20.0, gt=0)

    @field_validator("max_clip_s")
    @classmethod
    def max_clip_exceeds_min_clip(cls, value: float, info: ValidationInfo) -> float:
        min_clip_s = info.data.get("min_clip_s", 0.0)
        if value <= min_clip_s:
            raise ValueError("max_clip_s must be > min_clip_s")
        return value


class IdentifyConfig(_Strict):
    timeout_s: float = Field(default=10.0, gt=0)
    min_confidence: float = 50.0
    min_confidence_in_collection: float = 25.0
    """Live album sessions show correct identifications of owned records down to a
    confidence of about 31."""
    max_attempts: int = Field(default=6, ge=1)
    attempt_interval_growth_s: float = Field(default=6.0, ge=0)
    max_overrun_s: float = Field(default=10.0, ge=0)

    @field_validator("min_confidence_in_collection")
    @classmethod
    def collection_bar_not_stricter(cls, value: float, info: ValidationInfo) -> float:
        min_confidence = info.data.get("min_confidence")
        if min_confidence is not None and value > min_confidence:
            raise ValueError("min_confidence_in_collection must be <= min_confidence")
        return value


class DiscogsConfig(_Strict):
    usernames: list[str] = []
    cache_ttl_hours: float = Field(default=5.0, gt=0)
    timeout_s: float = Field(default=15.0, gt=0)
    min_additions_interval_s: float = Field(default=3600.0, ge=0)
    min_title_similarity: float = Field(default=0.8, ge=0, le=1)


class MusicBrainzConfig(_Strict):
    enabled: bool = False
    timeout_s: float = Field(default=15.0, gt=0)
    cache_ttl_days: float = Field(default=30.0, gt=0)


class WebhookConfig(_Strict):
    enabled: bool = False
    url: HttpUrl | None = None
    timeout_s: float = Field(default=5.0, gt=0)
    max_attempts: int = Field(default=5, ge=1)
    backoff_base_s: float = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def enabling_needs_a_url(self) -> WebhookConfig:
        if self.enabled and self.url is None:
            raise ValueError("url is required when the webhook is enabled")
        return self


class TurntableConfig(_Strict):
    max_quiet_dbfs: float = -80.0
    min_music_dbfs: float = -44.0
    max_groove_noise_dbfs: float = -66.0
    noise_floor_margin_db: float = 6.0

    min_needle_down_signal_s: float = 0.5
    min_playing_music_s: float = 1.5
    max_music_dip_s: float = 2.0
    min_gap_silence_s: float = 0.5
    max_gap_silence_s: float = 4.0
    min_run_out_silence_s: float = 6.0
    min_idle_silence_s: float = 8.0
    max_silence_s: float = 60.0
    max_needle_down_s: float = 30.0
    max_playing_s: float = 45.0 * 60.0

    @model_validator(mode="after")
    def groove_noise_bound_between_levels(self) -> TurntableConfig:
        if not (self.max_quiet_dbfs < self.max_groove_noise_dbfs < self.min_music_dbfs):
            raise ValueError(
                "max_groove_noise_dbfs must lie between max_quiet_dbfs "
                "and min_music_dbfs"
            )
        return self

    @model_validator(mode="after")
    def silence_windows_escalate(self) -> TurntableConfig:
        if not (
            self.max_gap_silence_s
            <= self.min_run_out_silence_s
            <= self.min_idle_silence_s
        ):
            raise ValueError(
                "silence windows must escalate: max_gap_silence_s <= "
                "min_run_out_silence_s <= min_idle_silence_s"
            )
        return self

    @model_validator(mode="after")
    def a_long_silence_outlasts_a_lifted_needle(self) -> TurntableConfig:
        if self.max_silence_s <= self.min_idle_silence_s:
            raise ValueError("max_silence_s must be > min_idle_silence_s")
        return self

    @model_validator(mode="after")
    def needle_down_outlasts_a_quiet_lead_in(self) -> TurntableConfig:
        if self.max_needle_down_s < self.min_idle_silence_s:
            raise ValueError("max_needle_down_s must be >= min_idle_silence_s")
        return self

    @model_validator(mode="after")
    def playing_is_the_most_patient_state(self) -> TurntableConfig:
        if self.max_playing_s <= self.max_needle_down_s:
            raise ValueError("max_playing_s must be > max_needle_down_s")
        return self


class EinkConfig(_Strict):
    enabled: bool = False
    driver: str = "epd13in3k"
    rotate: Literal[0, 90, 180, 270] = 0
    grayscale: bool = True
    min_progress_refresh_s: float = Field(default=30.0, ge=0)
    night_start_hour: int = Field(default=0, ge=0, le=23)
    night_end_hour: int = Field(default=7, ge=0, le=23)
    """The idle rotation stands still from the start hour to the end hour, local time,
    unless the panel is blank. Equal hours mean no night."""


class HistoryConfig(_Strict):
    enabled: bool = False
    dir: Path = Path("history")


class SuggestionsConfig(_Strict):
    enabled: bool = False
    min_repeat_interval_days: float = Field(default=14.0, ge=0)


class FactsConfig(_Strict):
    enabled: bool = False


class HomeConfig(_Strict):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def location_is_both_coordinates_or_neither(self) -> HomeConfig:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be set together")
        return self

    @property
    def location(self) -> Place | None:
        if self.latitude is None or self.longitude is None:
            return None
        return Place(self.latitude, self.longitude)


class WebConfig(_Strict):
    enabled: bool = False
    port: int = Field(default=8080, ge=1, le=65_535)
    hosts: list[str] = []
    """The names the web app is reached by, beyond this machine's own name and
    its addresses."""


class JournalConfig(_Strict):
    enabled: bool = False
    dir: Path = Path("journals")
    max_journals: int = Field(default=50, ge=1)
    levels: bool = True
    idle_level_period_s: float = Field(default=1.0, gt=0)

    @property
    def trace_dir(self) -> Path | None:
        """Where level traces are written, or None where none are."""
        return self.dir if self.enabled and self.levels else None


class ClipsConfig(_Strict):
    enabled: bool = False
    dir: Path = Path("clips")
    max_clips: int = Field(default=30, ge=1)


class WrongSecret(ValueError):
    """A secret that is missing, or that its service refused."""


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore")

    acrcloud_access_key: str = ""
    acrcloud_access_secret: str = ""
    acrcloud_host: str | None = None
    discogs_token: str = ""

    @staticmethod
    def from_environment(env_file: Path) -> Secrets:
        # _env_file is pydantic-settings' own init argument, which the
        # synthesized __init__ signature omits.
        return Secrets(_env_file=env_file)  # pyright: ignore[reportCallIssue]


class Config(_Strict):
    cache_dir: Path = Path("cache")
    """Where every cache is kept: the releases, the observed durations, the works and
    the places."""
    control_socket: Path = Path("control.sock")
    """Where a running process takes the requests of the other commands."""
    units: Units = Units.IMPERIAL
    """How every distance is written."""
    home: HomeConfig = HomeConfig()
    audio: AudioConfig = AudioConfig()
    identify: IdentifyConfig = IdentifyConfig()
    discogs: DiscogsConfig = DiscogsConfig()
    musicbrainz: MusicBrainzConfig = MusicBrainzConfig()
    webhook: WebhookConfig = WebhookConfig()
    turntable: TurntableConfig = TurntableConfig()
    eink: EinkConfig = EinkConfig()
    journal: JournalConfig = JournalConfig()
    clips: ClipsConfig = ClipsConfig()
    history: HistoryConfig = HistoryConfig()
    suggestions: SuggestionsConfig = SuggestionsConfig()
    facts: FactsConfig = FactsConfig()
    web: WebConfig = WebConfig()
    secrets: Secrets = Field(default_factory=lambda: Secrets.model_construct())
    """model_construct reads no environment, so a bare Config() carries nothing off the
    machine it was built on."""

    @model_validator(mode="after")
    def ranking_needs_a_history(self) -> Config:
        if self.suggestions.enabled and not self.history.enabled:
            raise ValueError("[suggestions] needs [history] enabled")
        if self.facts.enabled and not self.history.enabled:
            raise ValueError("[facts] needs [history] enabled")
        return self

    def dump(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"secrets"})


DEFAULT_CONFIG_NAME = "config.toml"


def load_config(config_path: str | Path = DEFAULT_CONFIG_NAME) -> Config:
    path = Path(config_path).resolve()
    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}. Run `now-spinning init` to write one."
        )

    return parse_config(path.read_text(encoding="utf-8"), path.parent)


def parse_config(toml: str, directory: Path) -> Config:
    """Roots relative paths at ``directory``, and reads the secrets in its .env."""
    raw = tomllib.loads(toml)
    if "secrets" in raw:
        raise ValueError("secrets: put the keys in .env instead")
    config = Config(**raw, secrets=Secrets.from_environment(directory / ".env"))
    _root_paths_at(config, directory)
    return config


def in_one_line(error: Exception) -> str:
    if not isinstance(error, ValidationError):
        return str(error)
    return "; ".join(
        ": ".join((".".join(map(str, fault["loc"])), fault["msg"])).removeprefix(": ")
        for fault in error.errors()
    )


def _root_paths_at(config: Config, directory: Path) -> None:
    _root_fields_at(config, directory)
    for section in vars(config).values():
        if isinstance(section, BaseModel):
            _root_fields_at(section, directory)


def _root_fields_at(model: BaseModel, directory: Path) -> None:
    for name, value in vars(model).items():
        if isinstance(value, Path):
            setattr(model, name, directory / value)
