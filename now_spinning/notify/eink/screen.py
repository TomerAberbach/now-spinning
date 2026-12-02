from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
from typing import ClassVar, TypeGuard

from ...idle_slot import IdleSlot
from ...place import Place
from ...playback import (
    Fact,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    SuggestedRelease,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
    clock_text,
)
from ...stats.origins import Origin, Stage
from ...stats.trace import TraceLine


@dataclass(frozen=True)
class LastTrackLine:
    position: str
    title: str
    artist: str | None

    @property
    def text(self) -> str:
        text = f"{self.position}  {self.title}".strip() if self.position else self.title
        if self.artist:
            # Wide padding: these lines are set without tracking, and a single
            # space around the dot is one more word gap.
            text = f"{text}   ·   {self.artist}"
        return text


@dataclass(frozen=True)
class BlankScreen:
    """What the panel is left on when it closes, or when the idle rotation has
    nothing to show."""


@dataclass(frozen=True)
class StatusScreen:
    kind: StatusKind
    last_track_line: LastTrackLine | None = None
    suggestion_line: ReleaseLine | None = None
    fact: str | None = None


@dataclass(frozen=True)
class HeldScreen:
    """The panel keeps what it shows."""

    fallback_screen: StatusScreen | None = None
    """Painted after a grace unless an event completes the hold first."""


@dataclass(frozen=True)
class IdleScreen:
    """The next screen of the idle rotation, which the sink builds from what it
    has kept of the playbacks before."""


@dataclass(frozen=True)
class ListeningScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.LISTENING
    heading: str
    subheading: str | None
    first_day: date
    """The day the first cell stands for."""
    minutes: tuple[int, ...]
    """Minutes listened, one a day from ``first_day`` through today."""


WEEKS = 52
"""Before the current week, as a year of contributions is drawn."""


@dataclass(frozen=True)
class DistanceScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.DISTANCE
    heading: str
    subheading: str | None


@dataclass(frozen=True)
class DecadeBar:
    decade: str
    """As "1950s"."""
    minutes: int
    amount: str
    """The minutes, written short: "41 h". Empty for none."""


@dataclass(frozen=True)
class DecadesScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.DECADES
    heading: str
    subheading: str | None
    bars: tuple[DecadeBar, ...]
    """One a decade, oldest first, from the first decade listened to through
    the last."""


@dataclass(frozen=True)
class TraceScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.TRACE
    heading: str
    subheading: str | None
    lines: tuple[TraceLine | None, ...]
    """A track each, in tracklist order, for every track of the sides heard,
    and None for a track unheard."""


@dataclass(frozen=True)
class ClockScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.CLOCK
    heading: str
    subheading: str | None
    minutes: tuple[int, ...]
    """Minutes listened in each hour of the day, from midnight."""
    hands_at: int
    """The minute of the day the hands show, from midnight."""


@dataclass(frozen=True)
class Arc:
    start: int
    end: int
    """Releases by their place along the line, ``start`` the earlier."""
    shared: int
    """How many names the two records share."""
    marked: bool
    """Drawn in black: the name credited on the most records links them."""


@dataclass(frozen=True)
class ConnectionsScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.CONNECTIONS
    heading: str
    subheading: str | None
    releases: int
    arcs: tuple[Arc, ...]
    decades: tuple[tuple[int, str], ...]
    """The place of the first record of each decade along the line, and its
    label."""


@dataclass(frozen=True)
class CollectionScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.COLLECTION
    heading: str
    subheading: str | None
    plays: tuple[int, ...]
    """One a release in the collection, the most played first."""


@dataclass(frozen=True)
class GenreBand:
    genre: str
    minutes: tuple[int, ...]
    """Minutes listened a week, from the first."""


@dataclass(frozen=True)
class GenresScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.GENRES
    heading: str
    subheading: str | None
    first_day: date
    """The day the first week begins on."""
    bands: tuple[GenreBand, ...]
    """Top to bottom, the most listened to in the middle."""


@dataclass(frozen=True)
class MostPlayedRow:
    title: str
    artist: str | None
    plays: int


@dataclass(frozen=True)
class MostPlayedScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.MOST_PLAYED
    heading: str
    subheading: str | None
    rows: tuple[MostPlayedRow, ...]
    """The most played first."""


def origin_texts(origins: Iterable[Origin]) -> list[str]:
    """The stages and the companies that did them, one phrase for the
    companies that did the same stages, in the order each first appears:
    "Recorded and mixed at A&R Studios", "Recorded at Forum Theatre and
    Capitol Studios"."""
    companies: dict[tuple[Stage, ...], list[str]] = {}
    for origin in origins:
        companies.setdefault(origin.stages, []).append(origin.company)
    return [
        f"{_capitalized(_listed([_stage_phrase(stage) for stage in stages]))} "
        f"at {_listed(names)}"
        for stages, names in companies.items()
    ]


def _stage_phrase(stage: Stage) -> str:
    return "sleeve printed" if stage is Stage.PRINTED else stage.value


def _listed(words: list[str]) -> str:
    """As "a, b and c"."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def _capitalized(text: str) -> str:
    return f"{text[0].upper()}{text[1:]}"


def stage_label(origin: Origin) -> str:
    """Its stages, short, for beside its point on a map."""
    return " · ".join(stage.value.capitalize() for stage in origin.stages)


@dataclass(frozen=True)
class OriginsScreen:
    slot: ClassVar[IdleSlot] = IdleSlot.ORIGINS
    title: str
    artist: str | None
    origins: tuple[Origin, ...]
    """In the order of their first stage."""
    home: Place | None


@dataclass(frozen=True)
class CardScreen:
    title: str
    artist: str | None
    release_title: str | None
    side: str
    """"" on a tracklist numbered straight through"""
    number: str
    progress: TrackProgress | None
    up_next: str
    """The next track on the side, or what ends with this one."""


IdleDrawable = (
    ListeningScreen
    | DistanceScreen
    | TraceScreen
    | ClockScreen
    | DecadesScreen
    | ConnectionsScreen
    | CollectionScreen
    | GenresScreen
    | MostPlayedScreen
    | OriginsScreen
)
"""The screens of the idle rotation."""
Drawable = CardScreen | StatusScreen | BlankScreen | IdleDrawable
Screen = Drawable | HeldScreen | IdleScreen


def screen_for(event: PlaybackEvent, last_track_line: LastTrackLine | None) -> Screen:
    match event:
        case TrackIdentified():
            return _card(event.now_playing)
        case TrackStarted():
            return HeldScreen(StatusScreen(StatusKind.UNIDENTIFIED, last_track_line))
        case TrackEnded(side_ended=True, record_ended=record_ended):
            # Held for the playback ending behind it, which arrives when the
            # run-out ends, with the fact and the suggestion.
            kind = StatusKind.END_OF_RECORD if record_ended else StatusKind.END_OF_SIDE
            return HeldScreen(StatusScreen(kind, last_track_line))
        case TrackEnded():
            return HeldScreen()
        case PlaybackStarted():
            return StatusScreen(StatusKind.NEEDLE_DOWN, last_track_line)
        case PlaybackEnded(ending=Lifted()):
            return IdleScreen()
        case PlaybackEnded(ending=SideEnded(fact=fact)):
            return StatusScreen(
                StatusKind.END_OF_SIDE, last_track_line, fact=_text(fact)
            )
        case PlaybackEnded(ending=RecordEnded(fact=fact, suggestion=suggestion)):
            return StatusScreen(
                StatusKind.END_OF_RECORD,
                last_track_line,
                suggestion_line=(
                    None if suggestion is None else suggested_line(suggestion)
                ),
                fact=_text(fact),
            )
        case _:
            raise ValueError(f"no screen for {event.type}")


def suggested_line(suggestion: SuggestedRelease) -> ReleaseLine:
    release = suggestion.release
    return ReleaseLine(artist=release.artist, title=release.title)


def _text(fact: Fact | None) -> str | None:
    return None if fact is None else fact.text


def is_played_out(screen: Screen) -> bool:
    return isinstance(screen, StatusScreen) and screen.kind in (
        StatusKind.END_OF_SIDE,
        StatusKind.END_OF_RECORD,
    )


def has_suggestion(screen: Screen) -> bool:
    return isinstance(screen, StatusScreen) and screen.suggestion_line is not None


def is_idle(screen: Screen | None) -> TypeGuard[IdleDrawable]:
    return isinstance(screen, IdleDrawable)


class StatusKind(StrEnum):
    NEEDLE_DOWN = "needle_down"
    END_OF_SIDE = "end_of_side"
    END_OF_RECORD = "end_of_record"
    UNIDENTIFIED = "unidentified"


@dataclass(frozen=True)
class ReleaseLine:
    artist: str | None
    title: str

    @property
    def text(self) -> str:
        # Title first: that is what to look for in the collection.
        return f"{self.title}   ·   {self.artist}" if self.artist else self.title


@dataclass(frozen=True)
class TrackProgress:
    elapsed_ms: int
    """Clamped into the running time: the playhead counts on past a track whose end it
    missed."""
    duration_ms: int

    def __post_init__(self) -> None:
        if self.duration_ms <= 0:
            raise ValueError("a progress bar needs a running time")
        object.__setattr__(
            self, "elapsed_ms", min(max(0, self.elapsed_ms), self.duration_ms)
        )

    @property
    def fraction(self) -> float:
        return self.elapsed_ms / self.duration_ms

    @property
    def shown_duration(self) -> str:
        return clock_text(self.duration_ms)

    def filled(self, bar_px: int) -> int:
        return round(bar_px * self.fraction)

    def advanced_by(self, ms: int) -> TrackProgress:
        return replace(self, elapsed_ms=self.elapsed_ms + ms)

    def completed(self) -> TrackProgress:
        return replace(self, elapsed_ms=self.duration_ms)


def _card(snapshot: NowPlayingSnapshot) -> CardScreen:
    track = snapshot.track
    return CardScreen(
        title=track.title,
        artist=snapshot.release.artist,
        release_title=snapshot.release.title or None,
        side=track.side,
        number=track.number,
        progress=TrackProgress(snapshot.play_offset_ms, track.duration_ms)
        if track.duration_ms
        else None,
        up_next=_up_next(snapshot),
    )


def bar(screen: Screen) -> TrackProgress | None:
    return screen.progress if isinstance(screen, CardScreen) else None


def _up_next(snapshot: NowPlayingSnapshot) -> str:
    next_track = snapshot.next_track
    if next_track is None:
        return "End of record"
    if next_track.side != snapshot.track.side:
        return "End of side"
    return next_track.title


def last_played_after(
    event: PlaybackEvent, previous_last_track_line: LastTrackLine | None
) -> LastTrackLine | None:
    if isinstance(event, TrackIdentified):
        return LastTrackLine(
            position=event.now_playing.track.position,
            title=event.now_playing.track.title,
            artist=event.now_playing.release.artist,
        )
    if isinstance(event, PlaybackEnded):
        return None
    return previous_last_track_line
