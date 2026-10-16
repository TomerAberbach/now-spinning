from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import InitVar, dataclass, field
from datetime import datetime, tzinfo
from enum import StrEnum
from functools import cached_property

from ..collection.places import Geography
from ..collection.release import Company, Release, Track
from ..history import History, ReleasePlays
from ..playback import Fact

MIN_COLLECTION = 20


class FactGroup(StrEnum):
    PLAYED = "played"
    AHEAD = "ahead"
    RECORD = "record"
    COLLECTION = "collection"
    HISTORY = "history"


@dataclass(frozen=True)
class FactContext:
    release: Release
    side: str
    """The side that just played."""
    collection: InitVar[Iterable[Release]]
    """Every release the user owns, this one among them."""
    history: History
    now: datetime
    side_started_at: datetime
    """When the side that just played went on."""
    geography: Geography | None = None
    """None where no home place is configured."""
    zone: tzinfo | None = None
    """The listener's zone. None reads each moment by the machine's rules for that
    moment, so a moment either side of a daylight-saving change keeps its own
    offset."""
    others: tuple[Release, ...] = field(init=False)
    """The releases under every other master, leaving out every pressing of this one."""

    def __post_init__(self, collection: Iterable[Release]) -> None:
        others = tuple(
            release for release in collection if not release.same_master(self.release)
        )
        object.__setattr__(self, "others", others)

    @property
    def masters(self) -> int:
        """How many masters the collection holds, this one counted once however many
        pressings of it there are."""
        return len(self.others) + 1

    def local(self, at: datetime) -> datetime:
        return at.astimezone(self.zone)

    def month(self, at: datetime) -> str:
        return f"{self.local(at):%B %Y}"

    def in_window(self) -> ReleasePlays | None:
        release_plays = self.history.plays.get(self.release.discogs_id)
        if release_plays is None:
            return None
        # The sides already played tonight are in the history by now, and a
        # count taken over them tells the listener what they just heard.
        return release_plays.before(self.side_started_at)

    def others_in_window(self) -> Iterator[ReleasePlays]:
        for release_id, release_plays in self.history.plays.items():
            if release_id != self.release.discogs_id:
                yield release_plays

    @property
    def sides_in_window(self) -> int:
        return sum(
            len(moments)
            for release_plays in self.history.plays.values()
            for moments in release_plays.sides.values()
        )

    @property
    def window(self) -> Window | None:
        began = self.history.began_at
        if began is None:
            return None
        # A month name reads as the whole month, which would claim weeks
        # the history does not cover.
        if (self.now - began).days < DAYS_PER_MONTH:
            local = self.local(began)
            return Window(began, f"{local.day} {local:%B}")
        return Window(began, self.month(began))

    def distance_to(self, company: Company) -> str | None:
        if self.geography is None:
            return None
        return self.geography.distance_to(company.discogs_id)

    @cached_property
    def played(self) -> list[Track]:
        return self.release.tracks_on_side(self.side)

    @cached_property
    def ahead(self) -> list[Track]:
        after = self.next_side
        return [] if after is None else self.release.tracks_on_side(after)

    @cached_property
    def next_side(self) -> str | None:
        """The next in tracklist order, which on a double LP can be on the other
        record."""
        return self._sides_after[0] if self._sides_after else None

    @cached_property
    def later(self) -> list[Track]:
        after = set(self._sides_after)
        return [track for track in self.release.tracks if track.side in after]

    @cached_property
    def _sides_after(self) -> tuple[str, ...]:
        sides = self.release.sides
        if self.side not in sides:
            return ()
        return sides[sides.index(self.side) + 1 :]


@dataclass(frozen=True)
class Window:
    """When the history began, and how a fact names the window."""

    began_at: datetime
    text: str

    def __str__(self) -> str:
        return self.text


DAYS_PER_MONTH = 30.44


@dataclass(frozen=True)
class FactShape:
    id: str
    group: FactGroup
    rarity: float
    """How few records the shape can speak about, 0 to 1, measured with scripts/facts.py
    --rates."""
    find: Callable[[FactContext], str | None]

    def __call__(self, context: FactContext) -> Fact | None:
        text = self.find(context)
        return None if text is None else Fact(text, self.id, self.group)


def length(tracks: Iterable[Track]) -> int | None:
    total = 0
    empty = True
    for track in tracks:
        if track.duration_ms is None:
            return None
        total += track.duration_ms
        empty = False
    return None if empty else total


def sides_of(release: Release) -> Iterator[tuple[str, list[Track]]]:
    for side in release.sides:
        yield side, release.tracks_on_side(side)


def named(release: Release) -> str:
    title = f'"{release.title}"'
    if release.credited_to_various:
        return title
    return f"{_possessive(release.artist)} {title}"


def _possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"
