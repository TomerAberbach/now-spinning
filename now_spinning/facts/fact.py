"""What a fact is, and what a shape is given to find one.

A fact is one sentence a side can end with. A shape is the rule that
produces one kind of them: what has to be true for it to fire, and the
sentence it writes when it is. Shapes are grouped by what they are about
rather than by where their data comes from, because that is what a listener
notices, and because the ranking rotates over those groups so that a side
that just played is talked about as often as the one ahead.

Nothing here reads a file, a clock or a collection. A shape receives a
:class:`Context` and answers with a sentence or with nothing, so a whole
catalog can be run against a real shelf offline (``scripts/facts.py``).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from enum import StrEnum
from typing import TYPE_CHECKING

from ..collection.places import Home, Place, miles_between
from ..collection.release import Company, Release, Track
from ..history import Played

if TYPE_CHECKING:
    from collections.abc import Iterable

# Days in an average month, for the shapes that measure a span in months and
# for the window a count names.
DAYS_PER_MONTH = 30.44


class Group(StrEnum):
    """What a fact is about.

    The ranking rotates over these, so the group a shape declares decides
    how often it competes rather than only how it reads.
    """

    PLAYED = "played"  # the side that just played
    AHEAD = "ahead"  # the side ahead
    RECORD = "record"  # the record itself
    SHELF = "shelf"  # this record against the rest of the shelf
    ARCHIVE = "archive"  # what the listening history has seen


@dataclass(frozen=True)
class Fact:
    """One sentence, and which shape wrote it."""

    text: str
    shape: str
    group: Group


@dataclass(frozen=True)
class Shape:
    """One kind of fact: when it fires, and what it says when it does.

    ``rarity`` is how few records the shape can speak about, from 0 to 1,
    and it is what orders two shapes that both fired. It is declared rather
    than counted, though counting it against the shelf would be the better
    answer: a shape's real rate is only knowable by running every shape over
    every side of every record, and the title comparisons in this catalog
    make that far too slow to do at the moment a side ends. The numbers here
    were measured over a 49-record collection with ``scripts/facts.py``, and
    that script is what to re-run when the catalog or the shelf changes.
    """

    id: str
    group: Group
    rarity: float
    find: Callable[[Context], str | None]

    def __call__(self, context: Context) -> Fact | None:
        text = self.find(context)
        return None if text is None else Fact(text, self.id, self.group)


@dataclass(frozen=True)
class Context:
    """The side that just ended, the record it is on, and the shelf around it.

    ``side`` is the side that just played. Everything a shape asks about
    what is coming goes through :attr:`next_side`, which is the next side in
    tracklist order rather than the physical flip: on a double LP that may
    be the other record of the set.
    """

    release: Release
    side: str
    shelf: Sequence[Release] = ()
    # Where the companies this install has looked up are, and where the
    # turntable is. Both absent on an install that has configured no
    # location, which is a distance nobody can measure rather than one
    # nobody wants: the shapes that would name one name the place instead.
    places: Mapping[int, Place] = field(default_factory=lambda: {})
    home: Home | None = None
    # What the archive has watched of each record, by release id, and when
    # it began watching. Empty on an install whose history is off, which is
    # a group of shapes with nothing to say rather than an error: everything
    # here is bounded by when the history began anyway.
    plays: Mapping[int, Played] = field(default_factory=lambda: {})
    began_at: datetime | None = None
    # When the side ended, which is what the play still going and the width
    # of the window are measured against. Without one the archive is read
    # as it stands.
    now: datetime | None = None
    # The zone of the room the turntable is in, for the shapes that read a
    # moment off the clock there. None is a context that cannot say where
    # it is, and the stored moment stands.
    zone: tzinfo | None = None

    def local(self, at: datetime) -> datetime:
        """A moment on the clock in the room the turntable is in.

        The history stamps every listen in UTC, and a listener's noon is
        their own: a record put on at nine in the evening in New York is
        stamped one in the morning.
        """
        return at if self.zone is None else at.astimezone(self.zone)

    def watched(self) -> Played | None:
        """What the archive saw of this record before tonight's play.

        The sides already played tonight are in the archive by the time a
        side ending is asked about, and a shape that counted them would be
        telling the listener what they just heard.
        """
        played = self.plays.get(self.release.discogs_id)
        if played is None or self.now is None:
            return played
        return played.before(self.now)

    def watched_elsewhere(self) -> Iterator[Played]:
        """What the archive saw of every other record."""
        for release_id, played in self.plays.items():
            if release_id != self.release.discogs_id:
                yield played

    @property
    def sides_watched(self) -> int:
        """How many sides the archive has seen go on, over every record."""
        return sum(
            len(moments)
            for played in self.plays.values()
            for moments in played.sides.values()
        )

    @property
    def window(self) -> str | None:
        """When the archive began watching, named no wider than it watched.

        A month name reads as the whole month, so an archive nine days old
        that named one would claim three weeks nobody was watching. Under a
        month the day is what it saw. Over one, the month is a rounding of a
        window at least that long.
        """
        began = self.began_at
        if began is None:
            return None
        if self.now is not None and (self.now - began).days < DAYS_PER_MONTH:
            return f"{began.day} {began:%B}"
        return f"{began:%B %Y}"

    def miles_to(self, company: Company) -> int | None:
        """How far a company is from the turntable, where both are known."""
        place = self.places.get(company.discogs_id)
        if place is None or self.home is None:
            return None
        return miles_between(place, self.home)

    @property
    def sides(self) -> tuple[str, ...]:
        """Every side of the release, in tracklist order."""
        return self.release.sides

    @property
    def next_side(self) -> str | None:
        """The side after the one that just played, where there is one.

        None on the last side, and on a release whose positions name no
        side at all, which is a tracklist with nothing to come after.
        """
        sides = self.sides
        if self.side not in sides:
            return None
        after = sides[sides.index(self.side) + 1 :]
        return after[0] if after else None

    @property
    def played(self) -> list[Track]:
        """The tracks of the side that just played."""
        return self.release.tracks_on_side(self.side)

    @property
    def ahead(self) -> list[Track]:
        """The tracks of the side after it, or nothing on the last side."""
        after = self.next_side
        return [] if after is None else self.release.tracks_on_side(after)

    @property
    def later(self) -> list[Track]:
        """Every track on a side after the one that just played.

        Wider than :attr:`ahead`, for the shapes that look forward over the
        whole rest of the record rather than only over the flip. Each track
        names the side it is on, so a sentence can still say where.
        """
        sides = self.sides
        if self.side not in sides:
            return []
        after = set(sides[sides.index(self.side) + 1 :])
        return [track for track in self.release.tracks if track.side in after]

    @property
    def others(self) -> list[Release]:
        """The rest of the shelf, without the record on the platter."""
        return [r for r in self.shelf if r.discogs_id != self.release.discogs_id]


def length(tracks: Iterable[Track]) -> int | None:
    """How long a run of tracks plays for, or None where one is undurationed.

    A total assembled from the tracks that happen to publish a duration
    would read as a side length while being short by however many tracks
    were left out, so a single missing duration withholds the whole answer.
    """
    total = 0
    empty = True
    for track in tracks:
        if track.duration_ms is None:
            return None
        total += track.duration_ms
        empty = False
    return None if empty else total


def sides_of(release: Release) -> Iterator[tuple[str, list[Track]]]:
    """Each side of a release and its tracks, in tracklist order."""
    for side in release.sides:
        yield side, release.tracks_on_side(side)


def possessive(name: str) -> str:
    """A name in the possessive: an apostrophe alone after a trailing s,
    since a band called The Friends does not press "The Friends's"."""
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def clock(ms: int) -> str:
    """A duration as a listener reads one off a sleeve: 4:12, or 1:02:30."""
    seconds = round(ms / 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
