"""Reading a listening history back.

What the archive amounts to, for whoever asks it a question: when each
record was last played, and how far back the account itself goes. A
recommendation needs both, because a record with no line at all is not one
that was never played. It is one nothing was watching, and how much that
says depends on whether the history is a week old or a year.

Everything the file format knows is in this package. A caller receives a
:class:`History` and never a line.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..files import as_object
from . import facts, playbacks, suggestions
from .files import lines, moment, release_id_of

# How long a record can sit between two of its sides and still be in the
# middle of one play. A flip takes a minute, and the same record put on
# again after dinner is a second play.
SAME_PLAY = timedelta(hours=1)


class Told:
    """Which facts have been said, and when.

    Two questions, because they are avoided differently. A shape said about
    one record should not be said about that record again for a long while,
    and it says nothing about the same shape on a different record. A group
    used a moment ago should stand aside for another group whatever record
    it was about, which is what keeps the side just played from being
    talked about twice running while the side ahead goes unmentioned.
    """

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
class Played:
    """Every time the history saw one record go on, oldest first.

    One moment per play, which is the record put on and its sides played
    however many of them went on: two sides within :data:`SAME_PLAY` of each
    other are one play. Not one per playback, which is a side, or a record
    played through once in an afternoon counts as four. Not one per listen
    either, though the history holds far more of those. A listen is a
    track, so counting them answers how many tracks a record has as much as
    how often it goes on, and every question here is about how often it
    goes on. Counting listens said a six-track record played once had
    played six times, ranked a twelve-track record above it on one play
    each, and measured the gap since it last went on between two tracks of
    the same side.

    The moments themselves rather than a count and a latest, because when
    in the day a record gets played is a question about all of them.

    ``sides`` splits every side that went on by which side it was, for the
    questions about one face of a record rather than the record: which side
    goes on more often, and how long it has been since the other one did. A
    playback nothing identified a side on is in no side.

    ``last_ended_at`` is when the last side ended, which is what tells a
    play that is over from one still going: the history holds a session's
    earlier sides as it goes, and :meth:`before` leaves those out.
    """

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
        """Every time the history saw that side play, oldest first."""
        return self.sides.get(side, ())

    def before(self, now: datetime) -> Played | None:
        """What the history had seen of this record before the play still
        going at ``now``, or None where that play is all it has seen.

        A side ending is asked about while its record is on the platter, and
        the sides already played tonight are in the archive by then. A count
        taken then would include them, and tell the listener about the last
        twenty minutes rather than about the record.
        """
        ended = self.last_ended_at
        if ended is None or not self.at or now - ended > SAME_PLAY:
            return self
        cut = self.at[-1]
        if cut > now:
            return self
        at = self.at[:-1]
        if not at:
            return None
        return Played(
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
    """A whole listening history, as the questions asked of it.

    ``began_at`` is the first moment the history recorded anything, which
    is the moment before which it knows nothing. A record missing from
    ``records`` was last played at some unknown moment before then, or
    never.
    """

    began_at: datetime | None = None
    records: Mapping[int, Played] = field(default_factory=lambda: {})
    # When each record was last put forward as the one to play next, whether
    # or not anyone took the suggestion.
    suggested: Mapping[int, datetime] = field(default_factory=lambda: {})
    # What has already been said about each record, taken from the same pass:
    # the archive is never pruned, so reading it twice at a side ending costs
    # twice as much every month it grows.
    told: Told = field(default_factory=lambda: Told({}, {}))

    def last_played(self, release_id: int) -> datetime | None:
        """When a record was last played, where the history saw it."""
        played = self.records.get(release_id)
        return played.last_at if played else None

    def each_play(self) -> Iterator[tuple[int, datetime]]:
        """Every play the history holds, as the record and when it went on."""
        for release_id, played in self.records.items():
            for at in played.at:
                yield release_id, at

    def last_suggested(self, release_id: int) -> datetime | None:
        """When a record was last suggested, where it was."""
        return self.suggested.get(release_id)


def read(directory: Path) -> History:
    """Every line the history holds, as the two answers taken from them.

    A directory that does not exist is an empty history rather than an
    error, because a session that has not written one yet is the ordinary
    case on a fresh install.
    """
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
        told=Told(shapes=shapes, groups=groups),
    )


def _played(
    playbacks: list[tuple[datetime, datetime | None]],
    sides: Mapping[str, tuple[datetime, ...]],
) -> Played:
    """A record's playbacks grouped into plays: a side that went on within
    :data:`SAME_PLAY` of the previous one ending is the same play."""
    plays: list[datetime] = []
    ended_at: datetime | None = None
    for started, ended in sorted(playbacks, key=lambda playback: playback[0]):
        if ended_at is None or started - ended_at > SAME_PLAY:
            plays.append(started)
        ended_at = ended or started
    return Played(at=tuple(plays), sides=sides, last_ended_at=ended_at)


def _side(line: dict[str, Any]) -> str | None:
    """Which side a playback was of, where anything named one."""
    side = line.get("side")
    return side if isinstance(side, str) and side else None
