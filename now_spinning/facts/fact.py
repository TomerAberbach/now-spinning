from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from enum import StrEnum

from ..collection.places import Geography
from ..collection.release import Company, Release, Track
from ..history import Played
from ..playback import Fact

DAYS_PER_MONTH = 30.44

MIN_SHELF = 20


class Group(StrEnum):
    PLAYED = "played"
    AHEAD = "ahead"
    RECORD = "record"
    SHELF = "shelf"
    ARCHIVE = "archive"


@dataclass(frozen=True)
class Shape:
    """``rarity`` is how few records the shape can speak about, 0 to 1,
    measured with ``scripts/facts.py --rates``."""

    id: str
    group: Group
    rarity: float
    find: Callable[[Context], str | None]

    def __call__(self, context: Context) -> Fact | None:
        text = self.find(context)
        return None if text is None else Fact(text, self.id, self.group)


@dataclass(frozen=True)
class Context:
    """``side`` is the side that just played. ``geography`` is None where no
    location is configured, ``now`` where the archive is read as it stands,
    and ``zone`` where a stored moment stands as stamped. ``next_side`` is
    the next in tracklist order, which on a double LP can be on the other
    record."""

    release: Release
    side: str
    shelf: Sequence[Release] = ()
    geography: Geography | None = None
    plays: Mapping[int, Played] = field(default_factory=lambda: {})
    began_at: datetime | None = None
    now: datetime | None = None
    zone: tzinfo | None = None

    def local(self, at: datetime) -> datetime:
        return at if self.zone is None else at.astimezone(self.zone)

    def watched(self) -> Played | None:
        played = self.plays.get(self.release.discogs_id)
        if played is None or self.now is None:
            return played
        # The sides already played tonight are in the archive by now, and a
        # count taken over them tells the listener what they just heard.
        return played.before(self.now)

    def watched_elsewhere(self) -> Iterator[Played]:
        for release_id, played in self.plays.items():
            if release_id != self.release.discogs_id:
                yield played

    @property
    def sides_watched(self) -> int:
        return sum(
            len(moments)
            for played in self.plays.values()
            for moments in played.sides.values()
        )

    @property
    def window(self) -> str | None:
        began = self.began_at
        if began is None:
            return None
        # A month name reads as the whole month, which would claim weeks
        # nobody was watching.
        if self.now is not None and (self.now - began).days < DAYS_PER_MONTH:
            return f"{began.day} {began:%B}"
        return f"{began:%B %Y}"

    def miles_to(self, company: Company) -> int | None:
        if self.geography is None:
            return None
        return self.geography.miles_to(company.discogs_id)

    @property
    def next_side(self) -> str | None:
        sides = self.release.sides
        if self.side not in sides:
            return None
        after = sides[sides.index(self.side) + 1 :]
        return after[0] if after else None

    @property
    def played(self) -> list[Track]:
        return self.release.tracks_on_side(self.side)

    @property
    def ahead(self) -> list[Track]:
        after = self.next_side
        return [] if after is None else self.release.tracks_on_side(after)

    @property
    def later(self) -> list[Track]:
        sides = self.release.sides
        if self.side not in sides:
            return []
        after = set(sides[sides.index(self.side) + 1 :])
        return [track for track in self.release.tracks if track.side in after]

    @property
    def others(self) -> list[Release]:
        return [r for r in self.shelf if r.discogs_id != self.release.discogs_id]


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


def possessive(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def clock(ms: int) -> str:
    seconds = round(ms / 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"
