from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import lines
from .lines import Lines, ListenLine, PlaybackLine

SAME_PLAY = timedelta(hours=1)
"""A flip takes a minute. The same record put on again after dinner is a second play."""

HEARD_SHARE = 0.5
"""The share of a track that must play for it to count as heard, as Last.fm
scrobbles. A side counts toward a play only once one of its tracks was heard."""

HEARD_AFTER_AT_MOST = timedelta(minutes=4)
"""Last.fm's cap on ``HEARD_SHARE``, so a long track counts before half of it
played. A track with no duration that was cut off must play this long."""

HEARD_SHORTEST = timedelta(seconds=30)
"""Last.fm's minimum track length. A shorter track is never heard."""


@dataclass(frozen=True)
class ReleasePlays:
    """``at`` holds one moment per play, oldest first: the record put on, with
    however many of its sides went on within ``SAME_PLAY`` of each other.
    Neither a playback (a side) nor a listen (a track) is a play. A playback
    counts only where one of its listens was heard, and one nothing identified a
    side on is in no side."""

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
    written = lines.read(directory)
    shapes: dict[tuple[int, str], datetime] = {}
    groups: dict[str, datetime] = {}
    for fact_line in written.facts:
        if fact_line.shape:
            key = (fact_line.release_id, fact_line.shape)
            shapes[key] = max(
                fact_line.started_at, shapes.get(key, fact_line.started_at)
            )
        if fact_line.group:
            groups[fact_line.group] = max(
                fact_line.started_at, groups.get(fact_line.group, fact_line.started_at)
            )
    suggested: dict[int, datetime] = {}
    for suggestion_line in written.suggestions:
        release_id = suggestion_line.release_id
        suggested[release_id] = max(
            suggestion_line.started_at,
            suggested.get(release_id, suggestion_line.started_at),
        )
    return History(
        began_at=written.began_at,
        plays=_plays(written),
        suggested=suggested,
        told_facts=ToldFacts(shapes=shapes, groups=groups),
    )


def _plays(written: Lines) -> dict[int, ReleasePlays]:
    listens = sorted(written.listens, key=lambda listen: listen.started_at)
    playbacks_by_release_id: dict[int, list[PlaybackLine]] = {}
    for playback in written.playbacks:
        if playback.release_id is None:
            continue
        on_side = _on_side(listens, playback)
        if any(
            heard(
                listen,
                playback,
                played_through=listen is not on_side[-1] or listen.ended_side,
            )
            for listen in on_side
        ):
            playbacks_by_release_id.setdefault(playback.release_id, []).append(playback)
    return {
        release_id: _played(heard_playbacks)
        for release_id, heard_playbacks in playbacks_by_release_id.items()
    }


def _on_side(listens: list[ListenLine], playback: PlaybackLine) -> list[ListenLine]:
    """The listens overlapping the side, oldest first, whatever release each was
    written with: a listen written while the record was in doubt has none.
    ``listens`` is sorted, and no listen starts before the one ahead of it
    ends."""
    side_ended_at = playback.ended_at or playback.started_at
    on_side: list[ListenLine] = []
    index = bisect_left(listens, side_ended_at, key=lambda listen: listen.started_at)
    for listen in (listens[earlier] for earlier in range(index - 1, -1, -1)):
        if (listen.ended_at or listen.started_at) <= playback.started_at:
            break
        on_side.append(listen)
    return on_side[::-1]


def heard(listen: ListenLine, playback: PlaybackLine, *, played_through: bool) -> bool:
    """Whether the track played within the side for ``HEARD_SHARE`` of it or
    ``HEARD_AFTER_AT_MOST``, whichever is shorter. Only the stretch after the
    needle drop counts, since a fingerprint dates a track dropped into partway
    from its true start. A track with no duration is heard where it played
    through to the next track or the run-out."""
    start = max(listen.started_at, playback.started_at)
    end = min(
        (at for at in (listen.ended_at, playback.ended_at) if at is not None),
        default=start,
    )
    if listen.duration_ms is None:
        length = (listen.ended_at or listen.started_at) - listen.started_at
        needed = timedelta(0) if played_through else HEARD_AFTER_AT_MOST
    else:
        length = timedelta(milliseconds=listen.duration_ms)
        needed = min(HEARD_SHARE * length, HEARD_AFTER_AT_MOST)
    return length >= HEARD_SHORTEST and end > start and end - start >= needed


def _played(heard_playbacks: list[PlaybackLine]) -> ReleasePlays:
    plays: list[datetime] = []
    sides: dict[str, list[datetime]] = {}
    ended_at: datetime | None = None
    for playback in sorted(heard_playbacks, key=lambda playback: playback.started_at):
        if ended_at is None or playback.started_at - ended_at > SAME_PLAY:
            plays.append(playback.started_at)
        if playback.side:
            sides.setdefault(playback.side, []).append(playback.started_at)
        ended_at = playback.ended_at or playback.started_at
    return ReleasePlays(
        at=tuple(plays),
        sides={side: tuple(at) for side, at in sides.items()},
        last_ended_at=ended_at,
    )
