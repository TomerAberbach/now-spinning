"""Configuration loading and validation.

Non-secret settings live in ``config.toml`` (sections ``[audio]``, ``[acr]``,
``[discogs]``, ``[webhook]``, ``[state]``, ``[eink]``, ``[journal]``). Secrets
come from the
environment or
``.env`` (``ACR_ACCESS_KEY``, ``ACR_ACCESS_SECRET``, ``ACR_HOST``,
``DISCOGS_TOKEN``). Everything is validated up front so a misconfigured Pi fails
loudly at startup instead of silently mis-detecting playback.

Every optional feature is switched by its section's ``enabled``, and nothing
else turns a section off: a setting left unset is a default, never a disabled
feature. All of them default off, so a section a config doesn't mention costs
nothing and a feature can't run on settings nobody wrote down;
``config.example.toml`` carries the recommended set to turn on. Options *within*
a section keep their own idiom — a bool of their own (``grayscale``,
``levels``) or a zero that means off (``progress_refresh_s``).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import httpx2
from dotenv import load_dotenv
from pydantic import (
    BaseModel,
    Field,
    HttpUrl,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict


def http_timeout(seconds: float) -> httpx2.Timeout:
    """A ``timeout_s`` setting as the four deadlines HTTP actually has.

    The number is a bound on each phase separately — connecting (name
    resolution included), writing the request, reading the response, and
    waiting for a free connection — rather than on the exchange as a whole.
    A call can therefore run to just under four times it before every
    deadline has been given its due.
    """
    return httpx2.Timeout(seconds)


class OwnedClient:
    """An HTTP client, and whether closing it is ours to do.

    Everything here that talks HTTP keeps one client for the process rather
    than a connection per call, since a fresh one pays for DNS and a TLS
    handshake on a Pi every time. A caller may pass its own in instead, and
    that one is not ours to close: it gets handed back open.
    """

    def __init__(self, session: httpx2.AsyncClient | None):
        self.session = session or httpx2.AsyncClient()
        self._ours = session is None

    async def aclose(self) -> None:
        if self._ours:
            await self.session.aclose()


class AudioConfig(BaseModel):
    device: str | None = Field(
        default=None,
        description="Input device name substring to match, or None for the default.",
    )
    sample_rate: int = Field(default=44_100, gt=0)
    channels: int = Field(default=2, gt=0)
    block_ms: int = Field(default=100, gt=0)  # analysis frame pulled from the ring
    sample_s: float = Field(default=12.0, gt=0)  # clip length handed to ACRCloud
    ring_s: float = 20.0  # ring buffer capacity (must exceed sample_s)

    @field_validator("ring_s")
    @classmethod
    def ring_must_hold_a_sample(cls, value: float, info: ValidationInfo) -> float:
        sample = info.data.get("sample_s", 0.0)
        if value < sample:
            raise ValueError("ring_s must be >= sample_s")
        return value


class StateConfig(BaseModel):
    # Level thresholds in dBFS (negative; closer to 0 is louder), measured over
    # the music band (see audio/levels.py), not broadband. Rumble and warp sit
    # below that band and hold a broadband level up through gaps, so broadband
    # thresholds cannot be carried over — every number here is 20-30 dB lower
    # than its broadband equivalent.
    silence_threshold_dbfs: float = -80.0  # below this we call it "quiet"
    music_threshold_dbfs: float = -44.0  # above this we call it "music"
    # The loudest a gap's groove noise plausibly gets. Deadband above this is
    # quiet playing (a soft passage, a fading tail), not a gap or run-out:
    # across measured sessions gaps and run-out settle onto a groove floor near
    # -83 dBFS in-band, while even pianissimo playing stays above -60.
    groove_noise_max_dbfs: float = -66.0
    noise_floor_margin_db: float = 6.0  # quiet-but-above-floor => surface noise

    # Timing windows, in seconds.
    needle_drop_debounce_s: float = 0.5
    music_debounce_s: float = 1.5  # sustained music before declaring "playing"
    # Music-level peaks this far apart still count as one continuous piece of
    # music: quiet ballads only cross the music threshold every second or two,
    # while a real gap has no music-level frames for gap_max_silence_s.
    music_gap_grace_s: float = 2.0
    silence_debounce_s: float = 0.5  # sustained quiet before declaring a gap
    gap_max_silence_s: float = 4.0
    run_out_min_silence_s: float = 6.0
    idle_confirm_silence_s: float = 8.0
    # A needle drop that hasn't reached music within this is not a needle drop:
    # it is hum, a ground loop, or a turntable left running. Generous next to
    # any lead-in groove, since the cost of giving up early is a missed first
    # track, while never giving up parks the machine in needle_down for good.
    needle_down_timeout_s: float = 30.0
    # Music with no gap at all for this long is not a record side: it is a
    # locked groove, or a line input left connected to something that isn't the
    # turntable. Nothing else ends `playing` without the music stopping, so
    # without this the state is held for as long as the source lasts. Well
    # clear of the longest LP side (~30 min), since giving up early on a
    # gapless side would drop a record that really is playing.
    playing_timeout_s: float = 45.0 * 60.0

    @field_validator("music_threshold_dbfs")
    @classmethod
    def music_above_silence(cls, value: float, info: ValidationInfo) -> float:
        silence = info.data.get("silence_threshold_dbfs")
        if silence is not None and value <= silence:
            raise ValueError(
                "music_threshold_dbfs must be greater (louder) than "
                "silence_threshold_dbfs"
            )
        return value

    @model_validator(mode="after")
    def groove_bound_between_thresholds(self) -> StateConfig:
        if not (
            self.silence_threshold_dbfs
            < self.groove_noise_max_dbfs
            < self.music_threshold_dbfs
        ):
            raise ValueError(
                "groove_noise_max_dbfs must lie between silence_threshold_dbfs "
                "and music_threshold_dbfs"
            )
        return self

    @model_validator(mode="after")
    def quiet_windows_escalate(self) -> StateConfig:
        """The silence cascade judges gap, then run-out, then stopped/idle;
        each window must be at least as long as the one before it, or later
        stages could never be reached."""
        if not (
            self.gap_max_silence_s
            <= self.run_out_min_silence_s
            <= self.idle_confirm_silence_s
        ):
            raise ValueError(
                "quiet windows must escalate: gap_max_silence_s <= "
                "run_out_min_silence_s <= idle_confirm_silence_s"
            )
        return self

    @model_validator(mode="after")
    def needle_down_outlasts_a_quiet_lead_in(self) -> StateConfig:
        """A needle drop onto a silent lead-in already falls back to idle after
        idle_confirm_silence_s; giving up on a noisy one sooner than that would
        make deadband lead-in grooves the stricter case."""
        if self.needle_down_timeout_s < self.idle_confirm_silence_s:
            raise ValueError("needle_down_timeout_s must be >= idle_confirm_silence_s")
        return self

    @model_validator(mode="after")
    def playing_is_the_most_patient_timeout(self) -> StateConfig:
        """Both timeouts give up on an input that never ends, but music is far
        better evidence of a record than signal is; giving up on it sooner than
        on mere signal would have the machine trust the weaker one longer."""
        if self.playing_timeout_s <= self.needle_down_timeout_s:
            raise ValueError("playing_timeout_s must be > needle_down_timeout_s")
        return self


class AcrConfig(BaseModel):
    host: str = "identify-eu-west-1.acrcloud.com"
    timeout_s: float = 10.0
    min_score: float = 50.0  # ACR score (0-100) below which we re-identify
    # Lower score bar when the match is also in the Discogs collection; owning
    # the record is strong evidence a weak fingerprint is still right. Live
    # sessions show correct collection-confirmed guesses down to ~31; a wrong
    # guess almost never fuzzy-matches an owned artist+title anyway.
    min_score_in_collection: float = 25.0
    # Attempts per entry into playing. Enough to span a whole LP track rather
    # than only its first minute: a track whose intro won't fingerprint is
    # otherwise abandoned while minutes of identifiable audio still play. Only
    # a track that never matches spends the whole budget.
    identify_max_attempts: int = Field(default=6, ge=1)
    # Playhead this far past the track's expected end with no gap seen means a
    # gapless transition was probably missed: re-identify to resync.
    overrun_grace_s: float = Field(default=10.0, ge=0)

    @field_validator("min_score_in_collection")
    @classmethod
    def collection_bar_not_stricter(cls, value: float, info: ValidationInfo) -> float:
        min_score = info.data.get("min_score")
        if min_score is not None and value > min_score:
            raise ValueError("min_score_in_collection must be <= min_score")
        return value


class DiscogsConfig(BaseModel):
    user_agent: str = "RecordKeeper/0.1 +https://github.com/you/record-keeper"
    # Collections to merge; empty means just the token's own identity. Every
    # listed collection other than the token owner's must be public on Discogs.
    usernames: list[str] = []
    username: str | None = None  # legacy single-collection key, merged into usernames
    cache_path: Path = Path("discogs_cache.json")
    cache_ttl_hours: float = 24.0
    # Floor between the targeted re-fetches an unrecognized record triggers.
    # A record that isn't in anyone's collection (a friend's, a borrowed one)
    # would otherwise ask Discogs again on every track it fails to match.
    additions_min_interval_s: float = Field(default=3600.0, ge=0)
    # Observed track durations measured from played sessions; fills
    # duration-less tracklists and feeds the mismatch report.
    durations_cache_path: Path = Path("durations_cache.json")
    match_threshold: float = 0.7  # difflib ratio floor for a track match

    @model_validator(mode="after")
    def fold_legacy_username(self) -> DiscogsConfig:
        if self.username and self.username not in self.usernames:
            self.usernames = [self.username, *self.usernames]
        return self


class WebhookConfig(BaseModel):
    enabled: bool = False  # off: journal the payload instead of POSTing it
    url: HttpUrl | None = None  # where to POST; required once enabled
    timeout_s: float = Field(default=5.0, gt=0)
    max_retries: int = Field(default=5, ge=1)  # at least one POST attempt
    backoff_base_s: float = Field(default=1.0, gt=0)

    @model_validator(mode="after")
    def enabling_needs_a_url(self) -> WebhookConfig:
        if self.enabled and self.url is None:
            raise ValueError("url is required when the webhook is enabled")
        return self


class EinkConfig(BaseModel):
    enabled: bool = False  # once on, a missing/failed panel disables itself again
    # waveshare_epd driver module to import on the Pi, e.g. "epd13in3k" for the
    # 13.3" mono HAT. Imported lazily; a missing driver disables the display
    # rather than crashing.
    driver: str = "epd13in3k"
    rotate: int = 0  # quarter turn applied to the rendered frame
    # Render text antialiased into the panel's four gray levels rather than
    # bilevel. At 88 PPI a bilevel grid quantizes a serif's hairlines to one
    # pixel or none, which reads as uneven stroke weight; four levels carry the
    # partial coverage instead. Full refreshes go through the 4-gray waveform,
    # which is slower and flashes more; the progress bar's band stays bilevel so
    # it keeps its flash-free partial refresh.
    grayscale: bool = True
    # TrueType font for the big title, replacing the bundled display serif.
    # A font that fails to load falls back to PIL's built-in bitmap font.
    font_path: Path | None = None
    # Advance the progress bar this often (seconds) via flash-free partial
    # refreshes; 0 leaves the bar at its offset when the event arrived.
    progress_refresh_s: float = Field(default=30.0, ge=0)

    @field_validator("rotate")
    @classmethod
    def rotate_is_quarter_turn(cls, value: int) -> int:
        if value not in (0, 90, 180, 270):
            raise ValueError("rotate must be one of 0, 90, 180, 270")
        return value


class JournalConfig(BaseModel):
    """The session journal's files (see docs/journal.md).

    Worth enabling on any session you might want to read back: a record's
    journal is ~350 KB against the ~400 MB of a recorded WAV, and its value is
    being there for the session nobody planned to debug.
    """

    # Whether records are written to JSONL files. The terminal is not on this
    # switch: every record renders there either way, and `-v` is what decides
    # which ones. Off leaves a run that says what it is doing and keeps nothing.
    enabled: bool = False
    dir: Path = Path("journals")
    # One journal per record played. Oldest are deleted past this many, at
    # startup and at each new file.
    keep_sessions: int = Field(default=50, ge=1)
    # The per-block level trace, which is most of a journal's size and all of
    # what makes a journal-only session sufficient to build an example from.
    levels: bool = True
    # Seconds of idle per journaled level. The service is idle almost all of
    # the time, and tracing that per block is most of what a long-running
    # journal would cost.
    idle_level_s: float = Field(default=1.0, gt=0)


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
    webhook: WebhookConfig = WebhookConfig()
    state: StateConfig = StateConfig()
    eink: EinkConfig = EinkConfig()
    journal: JournalConfig = JournalConfig()
    secrets: Secrets = Field(default_factory=Secrets)

    def snapshot(self) -> dict[str, Any]:
        """The settings in force, for the journal; secrets are left out.

        A recording outlives the thresholds it was made under, so a journal
        that can't say what they were is far less useful a year later.
        """
        return self.model_dump(mode="json", exclude={"secrets"})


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
    # An env-supplied ACR host overrides the TOML default.
    if secrets.acr_host:
        raw.setdefault("acr", {})["host"] = secrets.acr_host

    return Config(**raw, secrets=secrets)
