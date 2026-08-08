"""Configuration loading and validation.

Non-secret settings live in ``config.toml`` (sections ``[audio]``,
``[identify]``, ``[discogs]``, ``[webhook]``, ``[turntable]``, ``[eink]``,
``[journal]``, ``[history]``). Secrets come from the environment or the
``.env`` beside it
(``ACR_ACCESS_KEY``, ``ACR_ACCESS_SECRET``, ``ACR_HOST``, ``DISCOGS_TOKEN``),
which is also where the identification service is named at all. Everything is
validated up front so a misconfigured Pi fails loudly at startup instead of
silently mis-detecting playback.

The config file's directory is the whole of the install: a relative path in it
(a cache, the journal directory) is resolved against that directory rather than
against the working directory, and the secrets are read from the ``.env``
beside it. So a service started from anywhere writes beside the config file it
was given. An install amounts to the directory ``now-spinning init`` writes.

Every optional feature is switched by its section's ``enabled``, and nothing
else turns a section off: a setting left unset is a default, never a disabled
feature. All of them default off, so a section a config doesn't mention costs
nothing and a feature can't run on settings nobody wrote down;
``templates/config.toml`` contains the recommended set to turn on. Options
*within* a section keep their own idiom — a bool of their own (``grayscale``,
``levels``) or a zero that means off (``min_progress_refresh_s``). A tunable is
named for the bound it sets, ``min_`` or ``max_``, with its unit as the suffix.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    Field,
    HttpUrl,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import __version__

# What a config file is called when nobody says otherwise, in the directory the
# command was run from.
DEFAULT_CONFIG_NAME = "config.toml"


class AudioConfig(BaseModel):
    device: str | None = Field(
        default=None,
        description="Input device name substring to match, or None for the default.",
    )
    sample_rate: int = Field(default=44_100, gt=0)
    channels: int = Field(default=2, gt=0)
    block_ms: int = Field(default=100, gt=0)  # analysis block pulled from the ring
    clip_s: float = Field(default=12.0, gt=0)  # clip length handed to the identifier
    ring_s: float = 20.0  # ring buffer capacity (must exceed clip_s)

    @field_validator("ring_s")
    @classmethod
    def ring_must_hold_a_clip(cls, value: float, info: ValidationInfo) -> float:
        clip = info.data.get("clip_s", 0.0)
        if value < clip:
            raise ValueError("ring_s must be >= clip_s")
        return value


class TurntableConfig(BaseModel):
    # Level bounds in dBFS (negative; closer to 0 is louder), measured over the
    # music band (see audio/levels.py), not broadband. Rumble and warp sit
    # below that band and hold a broadband level up through gaps, so broadband
    # numbers cannot be carried over — every one here is 20-30 dB lower than
    # its broadband equivalent.
    max_quiet_dbfs: float = -80.0  # at most this loud is "quiet"
    min_music_dbfs: float = -44.0  # at least this loud is "music"
    # The loudest a gap's groove noise plausibly gets. Deadband above this is
    # quiet playing (a soft passage, a fading tail), not a gap or run-out:
    # across measured sessions gaps and run-out settle onto a groove floor near
    # -83 dBFS in-band, while even pianissimo playing stays above -60.
    max_groove_noise_dbfs: float = -66.0
    noise_floor_margin_db: float = 6.0  # quiet-but-above-floor => surface noise

    # Timing bounds, in seconds. A `min_` is how much of something it takes to
    # believe a state; a `max_` is how much of it the state can survive.
    min_needle_down_signal_s: float = 0.5  # sustained signal, music or not
    min_playing_music_s: float = 1.5  # sustained music before declaring "playing"
    # Music-level peaks at most this far apart still count as one continuous
    # piece of music: quiet ballads reach music level only every second or two,
    # while a real gap has no music-level blocks for max_gap_silence_s.
    max_music_gap_s: float = 2.0
    min_gap_silence_s: float = 0.5  # sustained quiet before declaring a gap
    max_gap_silence_s: float = 4.0  # quiet past this is more than a gap
    min_run_out_silence_s: float = 6.0  # + surface noise, on the last track
    min_idle_silence_s: float = 8.0  # without surface noise: the needle lifted
    # A needle drop that hasn't reached music within this is not a needle drop:
    # it is hum, a ground loop, or a turntable left running. Generous next to
    # any lead-in groove, since the cost of giving up early is a missed first
    # track, while never giving up parks the machine in needle_down for good.
    max_needle_down_s: float = 30.0
    # Music with no gap at all for this long is not a record side: it is a
    # locked groove, or a line input left connected to something that isn't the
    # turntable. Nothing else ends `playing` without the music stopping, so
    # without this the state is held for as long as the source lasts. Well
    # clear of the longest LP side (~30 min), since giving up early on a
    # gapless side would drop a record that really is playing.
    max_playing_s: float = 45.0 * 60.0

    @field_validator("min_music_dbfs")
    @classmethod
    def music_above_quiet(cls, value: float, info: ValidationInfo) -> float:
        quiet = info.data.get("max_quiet_dbfs")
        if quiet is not None and value <= quiet:
            raise ValueError(
                "min_music_dbfs must be greater (louder) than max_quiet_dbfs"
            )
        return value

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
        """The silence cascade judges gap, then run-out, then stopped/idle;
        each window must be at least as long as the one before it, or later
        stages could never be reached."""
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
    def needle_down_outlasts_a_quiet_lead_in(self) -> TurntableConfig:
        """A needle drop onto a silent lead-in already falls back to idle after
        min_idle_silence_s; giving up on a noisy one sooner than that would
        make deadband lead-in grooves the stricter case."""
        if self.max_needle_down_s < self.min_idle_silence_s:
            raise ValueError("max_needle_down_s must be >= min_idle_silence_s")
        return self

    @model_validator(mode="after")
    def playing_is_the_most_patient_state(self) -> TurntableConfig:
        """Both maxima give up on an input that never ends, but music is far
        better evidence of a record than signal is; giving up on it sooner than
        on mere signal would have the machine trust the weaker one longer."""
        if self.max_playing_s <= self.max_needle_down_s:
            raise ValueError("max_playing_s must be > max_needle_down_s")
        return self


class IdentifyConfig(BaseModel):
    # Which service is asked, and the credentials for it, come from the
    # environment: nothing here names one.
    timeout_s: float = 10.0
    min_confidence: float = 50.0  # match confidence (0-100) below which we re-identify
    # Lower confidence bar when the match is also in the Discogs collection;
    # owning the record is strong evidence a weakly accepted identification is
    # still right. Live sessions show correct collection-confirmed guesses down
    # to ~31; a wrong guess almost never fuzzy-matches an owned artist+title
    # anyway.
    min_confidence_in_collection: float = 25.0
    # Attempts per entry into playing. Enough to span a whole LP track rather
    # than only its first minute: a track whose intro won't fingerprint is
    # otherwise abandoned while minutes of identifiable audio still play. Only
    # a track that never matches uses every attempt.
    max_attempts: int = Field(default=6, ge=1)
    # Playhead this far past the track's expected end with no gap seen means a
    # segue was probably missed: re-identify to resync.
    max_overrun_s: float = Field(default=10.0, ge=0)

    @field_validator("min_confidence_in_collection")
    @classmethod
    def collection_bar_not_stricter(cls, value: float, info: ValidationInfo) -> float:
        min_confidence = info.data.get("min_confidence")
        if min_confidence is not None and value > min_confidence:
            raise ValueError("min_confidence_in_collection must be <= min_confidence")
        return value


class DiscogsConfig(BaseModel):
    # The name Discogs is given for this client. Their API asks a client to
    # identify itself by name and version, and answers a generic one with a 403.
    user_agent: str = (
        f"NowSpinning/{__version__} +https://github.com/TomerAberbach/now-spinning"
    )
    # Collections to merge; empty means just the token's own identity. Every
    # listed collection other than the token owner's must be public on Discogs.
    usernames: list[str] = []
    username: str | None = None  # legacy single-collection key, merged into usernames
    cache_path: Path = Path("discogs_cache.json")
    cache_ttl_hours: float = 24.0
    # Per-phase deadline on one Discogs request. A pass is a request per
    # release and gives up on the first that expires, so it is generous: the
    # next pass is minutes away, and a slow answer is worth waiting for.
    timeout_s: float = Field(default=15.0, gt=0)
    # Floor between the targeted fetches an unrecognized record triggers.
    # A record that isn't in anyone's collection (a friend's, a borrowed one)
    # would otherwise ask Discogs again on every track it fails to match.
    min_additions_interval_s: float = Field(default=3600.0, ge=0)
    # Observed track durations measured from played sessions; fills
    # duration-less tracklists and feeds the mismatch report.
    durations_cache_path: Path = Path("durations_cache.json")
    min_match_ratio: float = 0.8  # difflib ratio floor for a track title match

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
    # Waveshare's driver module for the panel, e.g. "epd13in3k" for the 13.3"
    # mono HAT. Imported lazily; a missing driver disables the display rather
    # than crashing.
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
    # Least time (seconds) between flash-free partial refreshes advancing the
    # progress bar; a long track ticks more slowly, so its ticks fit the panel's
    # partial budget. 0 leaves the bar at its offset when the event arrived.
    min_progress_refresh_s: float = Field(default=30.0, ge=0)

    @field_validator("rotate")
    @classmethod
    def rotate_is_quarter_turn(cls, value: int) -> int:
        if value not in (0, 90, 180, 270):
            raise ValueError("rotate must be one of 0, 90, 180, 270")
        return value


class HistoryConfig(BaseModel):
    """The listening history's files (see docs/history.md).

    The archive the analytics read, as against the journals, which record how
    one session was decided and are pruned within weeks. It is never pruned,
    because a line per track comes to about a megabyte a year.
    """

    enabled: bool = False
    dir: Path = Path("history")


class RecommendConfig(BaseModel):
    """What to put on next, suggested when a record finishes.

    Ranked against the listening history, so it needs one: with nothing
    played the ordering is by when each record was bought and little else.
    """

    enabled: bool = False
    # How long a record that was suggested waits before being suggested
    # again. Declining a suggestion changes nothing about when the record
    # last played, so without this the same one is put forward every night
    # until someone gives in and plays it. 0 suggests whatever ranks first,
    # however lately it was last put forward.
    min_repeat_interval_days: float = Field(default=14.0, ge=0)


class FactsConfig(BaseModel):
    """One sentence about the record, offered when a side ends.

    Ranked against the collection, so it needs one: the shapes that compare
    a record against the rest of the shelf are most of the catalog, and a
    session with no collection cache has nothing to compare against.
    """

    enabled: bool = False
    # Where the turntable is, which is what a distance is measured to. Not a
    # feature to turn on: unset means the distance is unknown rather than
    # unwanted, and a fact that would have named one names the plant
    # instead. Both must be set for either to count.
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    # Where the places looked up so far are kept. Resolved against the
    # config file's own directory, like every other path here.
    places_cache: Path = Path("places_cache.json")


class JournalConfig(BaseModel):
    """The session journal's files (see docs/journal.md).

    Worth enabling on any session you might want to read back: a record's
    journal is ~350 KB against the ~400 MB of a recorded WAV, and its value is
    being there for the session nobody planned to debug.
    """

    # Whether entries are written to JSONL files. The terminal is not on this
    # switch: every entry renders there either way, and `-v` is what decides
    # which ones. Off leaves a process that says what it is doing and keeps
    # nothing.
    enabled: bool = False
    dir: Path = Path("journals")
    # One journal per record played. Oldest are deleted past this many, at
    # startup and at each new file.
    max_sessions: int = Field(default=50, ge=1)
    # The per-block level trace, which is most of a journal's size and all of
    # what makes a journal-only session sufficient to build an example from.
    levels: bool = True
    # Seconds of idle covered by each journaled level, once quiet has outlasted
    # every rule that judges it. The service is idle almost all of the time, and
    # tracing that per block is most of what a long-running journal would cost.
    idle_level_period_s: float = Field(default=1.0, gt=0)


class Secrets(BaseSettings):
    """Secret values loaded from the environment / ``.env``.

    Reading them is what constructing one does, so nothing constructs one by
    default: :func:`from_environment` is where that happens, and it happens
    once, in :func:`load_config`.
    """

    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore")

    acr_access_key: str = ""
    acr_access_secret: str = ""
    acr_host: str | None = None  # optional override of the default region host
    discogs_token: str = ""

    @staticmethod
    def from_environment(env_file: Path) -> Secrets:
        """Whatever the environment and the named ``.env`` have to say.

        The file is named rather than searched for, because the one that
        applies is the one beside the config file rather than one in whatever
        directory the service was started from.
        """
        # `_env_file` is pydantic-settings' own init argument, and a type
        # checker sees only the fields it synthesizes an __init__ from.
        return Secrets(_env_file=env_file)  # pyright: ignore[reportCallIssue]


class Config(BaseModel):
    audio: AudioConfig = AudioConfig()
    identify: IdentifyConfig = IdentifyConfig()
    discogs: DiscogsConfig = DiscogsConfig()
    webhook: WebhookConfig = WebhookConfig()
    turntable: TurntableConfig = TurntableConfig()
    eink: EinkConfig = EinkConfig()
    journal: JournalConfig = JournalConfig()
    history: HistoryConfig = HistoryConfig()
    recommend: RecommendConfig = RecommendConfig()
    facts: FactsConfig = FactsConfig()
    # Empty unless a caller says otherwise. A default that read the ambient
    # ``.env`` would put whatever is on the developer's machine into every
    # ``Config()`` — including a replay's, whose whole claim is that it runs
    # on defaults.
    secrets: Secrets = Field(default_factory=lambda: Secrets.model_construct())

    @model_validator(mode="after")
    def suggesting_needs_a_history(self) -> Config:
        """A suggestion is ranked on what has been played and is written down
        beside it, so the feature it is built out of has to be on."""
        if self.recommend.enabled and not self.history.enabled:
            raise ValueError("[recommend] needs [history] enabled")
        return self

    def snapshot(self) -> dict[str, Any]:
        """The settings in force, for the journal; secrets are left out.

        A recording outlives the settings it was made under, so a journal
        that can't say what they were is far less useful a year later.
        """
        return self.model_dump(mode="json", exclude={"secrets"})


def load_config(config_path: str | Path = DEFAULT_CONFIG_NAME) -> Config:
    """Load and validate configuration from ``config.toml`` + environment.

    The one place the environment is read: everywhere else a ``Config`` is
    exactly what it was constructed with.

    Raises ``FileNotFoundError`` if the TOML file is missing and
    ``pydantic.ValidationError`` on any invalid value.
    """
    path = Path(config_path).resolve()
    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}. Run `now-spinning init` to write one."
        )

    with path.open("rb") as handle:
        raw = tomllib.load(handle)

    config = Config(**raw, secrets=Secrets.from_environment(path.parent / ".env"))
    _root_paths_at(config, path.parent)
    return config


def _root_paths_at(config: Config, directory: Path) -> None:
    """Resolve every path setting against the config file's directory.

    ``Path.__truediv__`` returns an absolute operand unchanged, so a setting
    naming an absolute path is left where it points.
    """
    config.discogs.cache_path = directory / config.discogs.cache_path
    config.discogs.durations_cache_path = (
        directory / config.discogs.durations_cache_path
    )
    config.facts.places_cache = directory / config.facts.places_cache
    config.journal.dir = directory / config.journal.dir
    config.history.dir = directory / config.history.dir
    if config.eink.font_path is not None:
        config.eink.font_path = directory / config.eink.font_path
