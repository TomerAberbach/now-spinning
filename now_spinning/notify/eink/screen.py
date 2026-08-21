"""What the panel shows, parsed from an event once.

Parsing an event into one of the screens below — once, as it arrives — is what
lets the rest of the module ask a screen what it draws instead of re-deriving
that from the event's ``now_playing`` at every repaint.

Every event maps to exactly one kind of screen: a :class:`Card` for a track the
panel can name, a :class:`Status` for the screens with only an icon and a
headline, a :class:`Blank` for the resting states, and :class:`Held` for the
events that leave the panel as it is.

A ``track_started`` holds rather than draws: nothing is known about the track
yet, and an identification almost always lands a moment later. What the hold
carries is the fallback for when one never does.
"""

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


def fmt_ms(ms: int) -> str:
    total = max(0, round(ms / 1000))
    return f"{total // 60}:{total % 60:02d}"


@dataclass(frozen=True)
class Progress:
    """How far into a track of known running time the playhead is.

    The elapsed time is clamped into the running time on construction: the
    local playhead overruns a track it kept counting through a missed
    boundary, and past its end there is no bar to draw, advance, or compare.
    """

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
        return fmt_ms(self.elapsed_ms)

    @property
    def shown_duration(self) -> str:
        return fmt_ms(self.duration_ms)

    def advanced_by(self, ms: int) -> Progress:
        return replace(self, elapsed_ms=self.elapsed_ms + ms)

    def completed(self) -> Progress:
        return replace(self, elapsed_ms=self.duration_ms)


@dataclass(frozen=True)
class Card:
    """The now-playing card: a track, where it sits, and what follows it."""

    title: str
    artist: str | None
    album: str | None
    side: str  # "" when the tracklist is numbered straight through
    number: str  # position within the side, "" when the tracklist gives none
    progress: Progress | None  # None when Discogs lists no running time
    up_next: str | None  # the next track on this side; None ends the side


class StatusKind(StrEnum):
    """The screens with no track of their own, by what they say."""

    NEEDLE_DOWN = "needle_down"  # a record just went on; nothing known yet
    END_OF_SIDE = "end_of_side"
    UNIDENTIFIED = "unidentified"  # playing, but identification never landed


@dataclass(frozen=True)
class LastPlayed:
    """The track a status screen looks back on."""

    position: str
    title: str
    artist: str | None

    @property
    def text(self) -> str:
        text = f"{self.position}  {self.title}".strip() if self.position else self.title
        if self.artist:
            # Padded wider than a word space: these lines are drawn without the
            # letter-spacing that gives the header's interpunct its air, and the
            # separator needs wider padding than the gaps between the words it
            # divides.
            text = f"{text}   ·   {self.artist}"
        return text


@dataclass(frozen=True)
class PlayNext:
    """The record to put on next, named under what just finished.

    A line on the end-of-side screen rather than a screen of its own: the
    two arrive within a step of each other, and a panel that drew both would
    flash twice to add one line to what it already showed.
    """

    artist: str
    title: str

    @property
    def text(self) -> str:
        # Read the other way round from what last played: the record first,
        # since that is what to go and find on the shelf.
        return f"{self.title}   ·   {self.artist}" if self.artist else self.title


@dataclass(frozen=True)
class Status:
    """An icon, a headline, what last played, what to play next, and a fact.

    ``fact`` is one sentence about the record, drawn under the tagged lines
    rather than behind a tag of its own: it is a sentence and they are
    names, and a tag column wide enough to label it would take the width
    the sentence needs.
    """

    kind: StatusKind
    last: LastPlayed | None = None
    play_next: PlayNext | None = None
    fact: str | None = None


@dataclass(frozen=True)
class Blank:
    """An empty panel.

    Idle is the resting state for as long as nothing plays, potentially days.
    The manual warns a held image burns in, so leave it blank: a white panel
    has nothing to retain. Stopped is idle a few seconds early, so it blanks
    too rather than flashing a screen of its own.
    """


@dataclass(frozen=True)
class Held:
    """No screen of its own: the panel keeps what it already shows.

    A gap between tracks is too brief to be worth a refresh. A playing event
    with no track named yet would flash a contextless card, so it holds too,
    and carries the ``fallback`` to draw if identification never lands.
    """

    fallback: Status | None = None


Drawable = Card | Status | Blank
Screen = Drawable | Held


def screen_for(event: PlaybackEvent, context: LastPlayed | None) -> Screen:
    """The screen an event puts on the panel.

    ``context`` is what a status screen names as last played. A total
    function of the two: whoever calls it decides what "last played" means,
    and nothing here probes an event for what it might be carrying.
    """
    match event:
        case TrackIdentified():
            return _card(event.now_playing)
        case TrackStarted():
            return Held(Status(StatusKind.UNIDENTIFIED, context))
        case TrackEnded(side_ended=True):
            # Held, because the ending behind this one carries what to put on
            # next and what the side was worth saying about, and the run-out
            # takes a dozen seconds to settle to idle before it arrives.
            # Drawing this one on the way would flash twice and leave the
            # screen someone is meant to act on incomplete in between.
            return Held(Status(StatusKind.END_OF_SIDE, context))
        case TrackEnded():
            return Held()
        case PlaybackStarted():
            return Status(StatusKind.NEEDLE_DOWN, context)
        case PlaybackEnded(ending=Lifted()):
            return Blank()
        case PlaybackEnded(ending=SideEnded(fact=fact)):
            # The end-of-side screen the side ending held back, filled in
            # with whatever the ending has to say. It is the whole of what
            # the panel draws for the ending, in one refresh.
            return Status(StatusKind.END_OF_SIDE, context, None, _text(fact))
        case PlaybackEnded(ending=RecordEnded(fact=fact, play_next=play_next)):
            return Status(
                StatusKind.END_OF_SIDE,
                context,
                (
                    None
                    if play_next is None
                    else PlayNext(artist=play_next.artist, title=play_next.title)
                ),
                _text(fact),
            )
        case _:
            raise ValueError(f"no screen for {event.type}")


def _text(fact: Fact | None) -> str | None:
    return None if fact is None else fact.text


def bar(screen: Screen) -> Progress | None:
    """The advancing bar on this screen, if it has one."""
    return screen.progress if isinstance(screen, Card) else None


def is_end_of_side(screen: Screen | None) -> bool:
    """Whether the screen is the one asking someone to get up and flip.

    It is the one screen a hold always resolves to. A track that never
    identifies is held on the chance it will, and is dropped where it does,
    but a side that ended stays ended: the ending behind it fills the screen
    in, and the grace draws it bare. It is also a screen that stands, for a
    hold, before the panel blanks itself. So whoever models what a hold
    comes to has to know which one it is.
    """
    return isinstance(screen, Status) and screen.kind is StatusKind.END_OF_SIDE


def content_key(screen: Screen) -> Screen:
    """Everything the screen shows except how far the bar has run, so ticks of
    one track share a key (partial refresh) while a track or state change
    differs (full)."""
    progress = bar(screen)
    if progress is None:
        return screen
    return replace(screen, progress=replace(progress, elapsed_ms=0))


def signature(screen: Screen) -> tuple[Screen, str | None]:
    """Everything a repaint would visibly change: the content, plus the elapsed
    time to the second the panel prints it to."""
    progress = bar(screen)
    return (content_key(screen), progress.shown_elapsed if progress else None)


def _card(np: NowPlayingSnapshot) -> Card:
    side = np.side
    return Card(
        title=np.track_title,
        artist=np.artist or None,
        album=np.release_title or None,
        side=side,
        # A tracklist numbered straight through rather than by side carries no
        # side letter, and the header is then the number alone — it must not
        # stand in for a side the track never had.
        number=np.track_position.removeprefix(side)
        or (str(np.track_index) if np.track_index else ""),
        progress=Progress(np.play_offset_ms, np.duration_ms)
        if np.duration_ms
        else None,
        up_next=_up_next(np, side),
    )


def _up_next(np: NowPlayingSnapshot, side: str) -> str | None:
    """The title of the track that follows this one on this side, if any.

    A next track on another side isn't what comes next: the side runs out
    first, and someone has to get up and flip it.
    """
    nxt = np.next_track
    if nxt is None or (nxt.side or side) != side:
        return None
    return nxt.track_title


def last_played(now_playing: NowPlayingSnapshot) -> LastPlayed:
    """What a status screen names as the track before it."""
    return LastPlayed(
        position=now_playing.track_position,
        title=now_playing.track_title,
        artist=now_playing.artist or None,
    )
