from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..files import as_object
from . import facts, playbacks, suggestions
from .files import lines, moment, release_id_of

SAME_PLAY = timedelta(hours=1)
"""A flip takes a minute. The same record put on again after dinner is a second play."""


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
                if (
                    kept := tuple(played_at for played_at in moments if played_at < cut)
                )
            },
            last_ended_at=None,
        )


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
class History:
    began_at: datetime | None = None
    plays: Mapping[int, ReleasePlays] = field(default_factory=lambda: {})
    suggested: Mapping[int, datetime] = field(default_factory=lambda: {})
    told_facts: ToldFacts = field(default_factory=lambda: ToldFacts({}, {}))

    def last_played(self, release_id: int) -> datetime | None:
        release_plays = self.plays.get(release_id)
        return release_plays.last_at if release_plays else None

    def each_play(self) -> Iterator[tuple[int, datetime]]:
        for release_id, release_plays in self.plays.items():
            for at in release_plays.at:
                yield release_id, at

    def last_suggested(self, release_id: int) -> datetime | None:
        return self.suggested.get(release_id)


def read(directory: Path) -> History:
    began_at: datetime | None = None
    playback_spans_by_release_id: dict[int, list[tuple[datetime, datetime | None]]] = {}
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
        release_id = release_id_of(line)
        if release_id is None:
            continue
        kind = line.get("kind")
        if kind == facts.KIND:
            fact_document = as_object(line.get("fact"))
            shape = fact_document.get("shape")
            group = fact_document.get("group")
            if isinstance(shape, str):
                key = (release_id, shape)
                shapes[key] = max(started_at, shapes.get(key, started_at))
            if isinstance(group, str):
                groups[group] = max(started_at, groups.get(group, started_at))
        elif kind == suggestions.KIND:
            suggested[release_id] = max(
                started_at, suggested.get(release_id, started_at)
            )
        elif kind == playbacks.KIND:
            playback_spans_by_release_id.setdefault(release_id, []).append(
                (started_at, moment(line.get("ended_at")))
            )
            side = _side(line)
            if side:
                on_side.setdefault(release_id, {}).setdefault(side, []).append(
                    started_at
                )
    return History(
        began_at=began_at,
        plays={
            release_id: _played(
                playback_spans,
                {
                    side: tuple(sorted(at))
                    for side, at in on_side.get(release_id, {}).items()
                },
            )
            for release_id, playback_spans in playback_spans_by_release_id.items()
        },
        suggested=suggested,
        told_facts=ToldFacts(shapes=shapes, groups=groups),
    )


def _side(line: dict[str, Any]) -> str | None:
    side = line.get("side")
    return side if isinstance(side, str) and side else None


def _played(
    playback_spans: list[tuple[datetime, datetime | None]],
    sides: Mapping[str, tuple[datetime, ...]],
) -> ReleasePlays:
    plays: list[datetime] = []
    ended_at: datetime | None = None
    for started, ended in sorted(playback_spans, key=lambda span: span[0]):
        if ended_at is None or started - ended_at > SAME_PLAY:
            plays.append(started)
        ended_at = ended or started
    return ReleasePlays(at=tuple(plays), sides=sides, last_ended_at=ended_at)
