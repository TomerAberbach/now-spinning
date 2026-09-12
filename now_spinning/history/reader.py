from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..files import as_object
from . import facts, playbacks, suggestions
from .files import lines, moment, release_id_of

# A flip takes a minute. The same record put on again after dinner is a
# second play.
SAME_PLAY = timedelta(hours=1)


class ToldFacts:
    def __init__(
        self,
        shapes: Mapping[tuple[int, str], datetime],
        groups: Mapping[str, datetime],
    ):
        self._shapes = shapes
        self._groups = groups

    def shape_told(self, release_id: int, shape: str) -> datetime | None:
        return self._shapes.get((release_id, shape))

    def group_told(self, group: str) -> datetime | None:
        return self._groups.get(group)


@dataclass(frozen=True)
class ReleasePlays:
    """``at`` holds one moment per play, oldest first: the record put on, with
    however many of its sides went on within ``SAME_PLAY`` of each other.
    Neither a playback (a side) nor a listen (a track) is a play. A playback
    nothing identified a side on is in no side."""

    at: tuple[datetime, ...]
    sides: Mapping[str, tuple[datetime, ...]] = field(default_factory=lambda: {})
    last_ended_at: datetime | None = None

    @property
    def plays(self) -> int:
        return len(self.at)

    @property
    def last_at(self) -> datetime:
        return self.at[-1]

    def on_side(self, side: str) -> tuple[datetime, ...]:
        return self.sides.get(side, ())

    def before(self, now: datetime) -> ReleasePlays | None:
        """What was seen before the play still going at ``now``, or None where
        that play is all of it."""
        ended = self.last_ended_at
        if ended is None or not self.at or now - ended > SAME_PLAY:
            return self
        cut = self.at[-1]
        if cut > now:
            return self
        at = self.at[:-1]
        if not at:
            return None
        return ReleasePlays(
            at=at,
            sides={
                side: kept
                for side, moments in self.sides.items()
                if (kept := tuple(m for m in moments if m < cut))
            },
            last_ended_at=None,
        )


@dataclass(frozen=True)
class History:
    began_at: datetime | None = None
    records: Mapping[int, ReleasePlays] = field(default_factory=lambda: {})
    suggested: Mapping[int, datetime] = field(default_factory=lambda: {})
    told: ToldFacts = field(default_factory=lambda: ToldFacts({}, {}))

    def last_played(self, release_id: int) -> datetime | None:
        played = self.records.get(release_id)
        return played.last_at if played else None

    def each_play(self) -> Iterator[tuple[int, datetime]]:
        for release_id, played in self.records.items():
            for at in played.at:
                yield release_id, at

    def last_suggested(self, release_id: int) -> datetime | None:
        return self.suggested.get(release_id)


def read(directory: Path) -> History:
    began_at: datetime | None = None
    went_on: dict[int, list[tuple[datetime, datetime | None]]] = {}
    on_side: dict[int, dict[str, list[datetime]]] = {}
    suggested: dict[int, datetime] = {}
    shapes: dict[tuple[int, str], datetime] = {}
    groups: dict[str, datetime] = {}
    for line in lines(directory):
        started_at = moment(line.get("started_at"))
        if started_at is None:
            continue
        if began_at is None or started_at < began_at:
            began_at = started_at
        record = release_id_of(line)
        if record is None:
            continue
        kind = line.get("kind")
        if kind == facts.KIND:
            fact = as_object(line.get("fact"))
            shape = fact.get("shape")
            group = fact.get("group")
            if isinstance(shape, str):
                key = (record, shape)
                shapes[key] = max(started_at, shapes.get(key, started_at))
            if isinstance(group, str):
                groups[group] = max(started_at, groups.get(group, started_at))
        elif kind == suggestions.KIND:
            suggested[record] = max(started_at, suggested.get(record, started_at))
        elif kind == playbacks.KIND:
            went_on.setdefault(record, []).append(
                (started_at, moment(line.get("ended_at")))
            )
            side = _side(line)
            if side:
                on_side.setdefault(record, {}).setdefault(side, []).append(started_at)
    return History(
        began_at=began_at,
        records={
            release_id: _played(
                sides_played,
                {
                    side: tuple(sorted(at))
                    for side, at in on_side.get(release_id, {}).items()
                },
            )
            for release_id, sides_played in went_on.items()
        },
        suggested=suggested,
        told=ToldFacts(shapes=shapes, groups=groups),
    )


def _played(
    playbacks: list[tuple[datetime, datetime | None]],
    sides: Mapping[str, tuple[datetime, ...]],
) -> ReleasePlays:
    plays: list[datetime] = []
    ended_at: datetime | None = None
    for started, ended in sorted(playbacks, key=lambda playback: playback[0]):
        if ended_at is None or started - ended_at > SAME_PLAY:
            plays.append(started)
        ended_at = ended or started
    return ReleasePlays(at=tuple(plays), sides=sides, last_ended_at=ended_at)


def _side(line: dict[str, Any]) -> str | None:
    side = line.get("side")
    return side if isinstance(side, str) and side else None
