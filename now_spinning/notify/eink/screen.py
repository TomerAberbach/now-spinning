"""What the panel shows, parsed from an event once.

Parsing an event into one of the screens below — once, as it arrives — is what
lets the rest of the module ask a screen what it draws instead of re-deriving
that from the event's ``now_playing`` at every repaint.

Every event maps to exactly one kind of screen: a :class:`Card` for a track the
panel can name, a :class:`Status` for the screens with only an icon and a
headline, a :class:`Blank` for the resting states, and :class:`Held` for the
events that leave the panel as it is.

A ``track_started`` holds rather than draws: nothing is known about the track
yet, and an identification arrives a moment later. The hold contains the
fallback for when none does.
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


def _fmt_ms(ms: int) -> str:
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
        return _fmt_ms(self.elapsed_ms)

    @property
    def shown_duration(self) -> str:
        return _fmt_ms(self.duration_ms)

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
    UNIDENTIFIED = "unidentified"  # playing, but identification never arrived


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
    and contains the ``fallback`` to draw if identification never arrives.
    """

    fallback: Status | None = None


Drawable = Card | Status | Blank
Screen = Drawable | Held


def screen_for(event: PlaybackEvent, context: LastPlayed | None) -> Screen:
    """The screen an event puts on the panel.

    ``context`` is what a status screen names as last played. A total
    function of the two: whoever calls it decides what "last played" means,
    and nothing here probes an event for what it might contain.
    """
    match event:
        case TrackIdentified():
            return _card(event.now_playing)
        case TrackStarted():
            return Held(Status(StatusKind.UNIDENTIFIED, context))
        case TrackEnded(side_ended=True):
            # Held, because the ending behind this one contains what to put on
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
                    else PlayNext(
                        artist=play_next.release.artist, title=play_next.release.title
                    )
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


def _card(snapshot: NowPlayingSnapshot) -> Card:
    track = snapshot.track
    return Card(
        title=track.title,
        artist=snapshot.release.artist or None,
        album=snapshot.release.title or None,
        side=track.side,
        number=track.number,
        progress=Progress(snapshot.play_offset_ms, track.duration_ms)
        if track.duration_ms
        else None,
        up_next=_up_next(snapshot, track.side),
    )


def _up_next(snapshot: NowPlayingSnapshot, side: str) -> str | None:
    """The title of the track that follows this one on this side, if any.

    A next track on another side isn't what comes next: the side runs out
    first, and someone has to get up and flip it.
    """
    nxt = snapshot.next_track
    if nxt is None or (nxt.side or side) != side:
        return None
    return nxt.title


def last_played_after(
    event: PlaybackEvent, before: LastPlayed | None
) -> LastPlayed | None:
    """What a status screen after ``event`` names as last played, given what
    one before it named.

    Only an identified track says what is playing, and most events are not
    one: a side end reached through a gap is the gap's successor, not the
    track's. So the last track named stands until another is, and a playback
    ending ends that continuity: once the panel clears, the next record
    starts with nothing to look back on.
    """
    if isinstance(event, TrackIdentified):
        return LastPlayed(
            position=event.now_playing.track.position,
            title=event.now_playing.track.title,
            artist=event.now_playing.release.artist or None,
        )
    if isinstance(event, PlaybackEnded):
        return None
    return before
