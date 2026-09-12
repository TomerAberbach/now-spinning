from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from ...playback import (
    Fact,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)


def _fmt_ms(ms: int) -> str:
    total = max(0, round(ms / 1000))
    return f"{total // 60}:{total % 60:02d}"


@dataclass(frozen=True)
class TrackProgress:
    """``elapsed_ms`` is clamped into the running time: the playhead counts on
    past a track whose end it missed."""

    elapsed_ms: int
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
    def shown_elapsed(self) -> str:
        return _fmt_ms(self.elapsed_ms)

    @property
    def shown_duration(self) -> str:
        return _fmt_ms(self.duration_ms)

    def advanced_by(self, ms: int) -> TrackProgress:
        return replace(self, elapsed_ms=self.elapsed_ms + ms)

    def completed(self) -> TrackProgress:
        return replace(self, elapsed_ms=self.duration_ms)


@dataclass(frozen=True)
class CardScreen:
    title: str
    artist: str | None
    album: str | None
    side: str  # "" on a tracklist numbered straight through
    number: str
    progress: TrackProgress | None
    next_track: str | None  # None: the side ends with this track


class StatusKind(StrEnum):
    NEEDLE_DOWN = "needle_down"
    END_OF_SIDE = "end_of_side"
    UNIDENTIFIED = "unidentified"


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
class SuggestionLine:
    artist: str
    title: str

    @property
    def text(self) -> str:
        # Record first: that is what to look for on the shelf.
        return f"{self.title}   ·   {self.artist}" if self.artist else self.title


@dataclass(frozen=True)
class StatusScreen:
    kind: StatusKind
    last_track_line: LastTrackLine | None = None
    suggestion_line: SuggestionLine | None = None
    fact: str | None = None


@dataclass(frozen=True)
class BlankScreen:
    """Idle can last days, and a held image burns in."""


@dataclass(frozen=True)
class HeldScreen:
    """The panel keeps what it shows. ``fallback_screen`` is drawn after a
    grace unless an event completes the hold first."""

    fallback_screen: StatusScreen | None = None


Drawable = CardScreen | StatusScreen | BlankScreen
Screen = Drawable | HeldScreen


def screen_for(event: PlaybackEvent, last_track_line: LastTrackLine | None) -> Screen:
    match event:
        case TrackIdentified():
            return _card(event.now_playing)
        case TrackStarted():
            return HeldScreen(StatusScreen(StatusKind.UNIDENTIFIED, last_track_line))
        case TrackEnded(side_ended=True):
            # Held for the playback ending behind it, which arrives once the
            # run-out settles, with the fact and the record to play next.
            return HeldScreen(StatusScreen(StatusKind.END_OF_SIDE, last_track_line))
        case TrackEnded():
            return HeldScreen()
        case PlaybackStarted():
            return StatusScreen(StatusKind.NEEDLE_DOWN, last_track_line)
        case PlaybackEnded(ending=Lifted()):
            return BlankScreen()
        case PlaybackEnded(ending=SideEnded(fact=fact)):
            return StatusScreen(
                StatusKind.END_OF_SIDE, last_track_line, None, _text(fact)
            )
        case PlaybackEnded(ending=RecordEnded(fact=fact, suggestion=suggestion)):
            return StatusScreen(
                StatusKind.END_OF_SIDE,
                last_track_line,
                (
                    None
                    if suggestion is None
                    else SuggestionLine(
                        artist=suggestion.release.artist, title=suggestion.release.title
                    )
                ),
                _text(fact),
            )
        case _:
            raise ValueError(f"no screen for {event.type}")


def _text(fact: Fact | None) -> str | None:
    return None if fact is None else fact.text


def bar(screen: Screen) -> TrackProgress | None:
    return screen.progress if isinstance(screen, CardScreen) else None


def is_end_of_side(screen: Screen | None) -> bool:
    return isinstance(screen, StatusScreen) and screen.kind is StatusKind.END_OF_SIDE


def content_key(screen: Screen) -> Screen:
    progress = bar(screen)
    if progress is None:
        return screen
    return replace(screen, progress=replace(progress, elapsed_ms=0))


def signature(screen: Screen) -> tuple[Screen, str | None]:
    progress = bar(screen)
    # To the second shown, so a tick that prints the same time is unchanged.
    return (content_key(screen), progress.shown_elapsed if progress else None)


def _card(snapshot: NowPlayingSnapshot) -> CardScreen:
    track = snapshot.track
    return CardScreen(
        title=track.title,
        artist=snapshot.release.artist or None,
        album=snapshot.release.title or None,
        side=track.side,
        number=track.number,
        progress=TrackProgress(snapshot.play_offset_ms, track.duration_ms)
        if track.duration_ms
        else None,
        next_track=_next_track_title(snapshot, track.side),
    )


def _next_track_title(snapshot: NowPlayingSnapshot, side: str) -> str | None:
    next_track = snapshot.next_track
    # A track with no side is on this one.
    if next_track is None or (next_track.side or side) != side:
        return None
    return next_track.title


def last_played_after(
    event: PlaybackEvent, previous_last_track_line: LastTrackLine | None
) -> LastTrackLine | None:
    if isinstance(event, TrackIdentified):
        return LastTrackLine(
            position=event.now_playing.track.position,
            title=event.now_playing.track.title,
            artist=event.now_playing.release.artist or None,
        )
    if isinstance(event, PlaybackEnded):
        return None
    return previous_last_track_line
