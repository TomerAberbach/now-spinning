from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import accumulate
from pathlib import Path

from ..config import HistoryConfig
from ..files import Version, version
from ..playback import SAME_PLAY
from . import lines
from .files import month_files
from .lines import FactLine, Lines, ListenLine, PlaybackLine, SuggestionLine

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
    at: tuple[datetime, ...]
    """One moment per play, oldest first: the record put on, with however many of its
    sides went on within SAME_PLAY of each other. Neither a playback (a side) nor a
    listen (a track) is a play. A playback counts only where one of its listens was
    heard."""
    sides: Mapping[str | None, tuple[datetime, ...]] = field(default_factory=lambda: {})
    """The sides put on and heard, under None where the side has no name."""
    last_ended_at: datetime | None = None

    @property
    def plays(self) -> int:
        return len(self.at)

    @property
    def last_at(self) -> datetime:
        return self.at[-1]

    @property
    def sides_played(self) -> int:
        return sum(len(moments) for moments in self.sides.values())

    def on_side(self, side: str) -> tuple[datetime, ...]:
        return self.sides.get(side, ())

    def joined_play_began_at(self, side_started_at: datetime) -> datetime | None:
        """When the play that a side going on at ``side_started_at`` joins
        began, or None where the side begins a play of its own."""
        ended = self.last_ended_at
        if ended is None or not self.at or not _same_play(ended, side_started_at):
            return None
        began_at = self.at[-1]
        return None if began_at > side_started_at else began_at

    def before(self, side_started_at: datetime) -> ReleasePlays | None:
        """What was seen before the play that a side going on at
        ``side_started_at`` joins, or None where that play is all of it."""
        cut = self.joined_play_began_at(side_started_at)
        if cut is None:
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
class Play:
    """A play's record, and when the play began."""

    release_id: int
    began_at: datetime

    def suggested(self, suggestion_line: SuggestionLine) -> bool:
        """Whether the suggestion was made within this play, after one of its
        sides."""
        return (
            suggestion_line.after_release_id == self.release_id
            and suggestion_line.started_at >= self.began_at
        )


@dataclass(frozen=True)
class History:
    began_at: datetime | None = None
    plays: Mapping[int, ReleasePlays] = field(default_factory=lambda: {})
    told_facts: ToldFacts = field(default_factory=lambda: ToldFacts({}, {}))
    listens: tuple[ListenLine, ...] = ()
    """Every track played, identified or not, in the order written."""
    playbacks: tuple[PlaybackLine, ...] = ()
    """Every side played, identified or not, in the order written."""
    suggestions: tuple[SuggestionLine, ...] = ()
    facts: tuple[FactLine, ...] = ()
    """Every fact told, in the order written."""

    def last_played(self, release_id: int) -> datetime | None:
        release_plays = self.plays.get(release_id)
        return release_plays.last_at if release_plays else None

    def each_play(self) -> Iterator[tuple[int, datetime]]:
        for release_id, release_plays in self.plays.items():
            for at in release_plays.at:
                yield release_id, at

    def suggested_at(self, *, outside: Play | None = None) -> dict[int, datetime]:
        """When each release was last suggested, passing over the suggestions
        made within ``outside``, where it is given."""
        latest: dict[int, datetime] = {}
        for suggestion_line in self.suggestions:
            if outside is not None and outside.suggested(suggestion_line):
                continue
            release_id = suggestion_line.release_id
            if (
                release_id not in latest
                or suggestion_line.started_at > latest[release_id]
            ):
                latest[release_id] = suggestion_line.started_at
        return latest

    def last_play(self, release_id: int) -> Play | None:
        """The last play of ``release_id``, however long ago it ended."""
        began_at = self.last_played(release_id)
        return None if began_at is None else Play(release_id, began_at)

    def current_play(self, release_id: int, side_started_at: datetime) -> Play:
        """The play of ``release_id`` that a side going on at
        ``side_started_at`` joins: the last play, where its last side ended
        within SAME_PLAY of this one, and a play beginning with this side
        otherwise."""
        release_plays = self.plays.get(release_id)
        began_at = (
            None
            if release_plays is None
            else release_plays.joined_play_began_at(side_started_at)
        )
        return Play(release_id, began_at or side_started_at)


def build_history_reader(config: HistoryConfig) -> HistoryReader | None:
    """None where the history is off."""
    return HistoryReader(config.dir) if config.enabled else None


def read(directory: Path) -> History:
    return HistoryReader(directory).read()


class HistoryReader:
    """Reads the history in ``directory``, parsing again only the month files
    that changed since the last read. The history is never pruned, and only the
    current month changes."""

    def __init__(self, directory: Path):
        self._directory = directory
        self._months: dict[Path, tuple[Version | None, Lines]] = {}

    def read(self) -> History:
        months = {path: self._month(path) for path in month_files(self._directory)}
        self._months = months
        return _history(lines.merged(month for _, month in months.values()))

    def _month(self, path: Path) -> tuple[Version | None, Lines]:
        # Before the file, so one written to while it is read is read again.
        month_version = version(path)
        cached = self._months.get(path)
        if cached is not None and cached[0] == month_version:
            return cached
        return month_version, lines.read_month(path)


def _history(written: Lines) -> History:
    return History(
        began_at=written.began_at,
        plays=_plays(written),
        suggestions=written.suggestions,
        told_facts=_told_facts(written.facts),
        listens=written.listens,
        playbacks=written.playbacks,
        facts=written.facts,
    )


def _plays(written: Lines) -> dict[int, ReleasePlays]:
    listens = _ListensByStart(written.listens)
    playbacks_by_release_id: dict[int, list[PlaybackLine]] = {}
    for playback in written.playbacks:
        if playback.release_id is not None and _side_heard(
            listens.on_side(playback), playback
        ):
            playbacks_by_release_id.setdefault(playback.release_id, []).append(playback)
    return {
        release_id: _played(heard_playbacks)
        for release_id, heard_playbacks in playbacks_by_release_id.items()
    }


class _ListensByStart:
    """The listens sorted by start, beside the latest end among each prefix of
    them, so the scan for a side's listens stops where no earlier listen can
    reach into the side even when listens overlap."""

    def __init__(self, listens: Iterable[ListenLine]):
        self._listens = sorted(listens, key=lambda listen: listen.started_at)
        self._ended_by = list(
            accumulate((listen.ends_at for listen in self._listens), max)
        )

    def on_side(self, playback: PlaybackLine) -> list[ListenLine]:
        """The listens overlapping the side, oldest first, whatever release each
        was written with: a listen written while the record was in doubt has
        none."""
        on_side: list[ListenLine] = []
        index = bisect_left(
            self._listens, playback.ends_at, key=lambda listen: listen.started_at
        )
        for earlier in range(index - 1, -1, -1):
            if self._ended_by[earlier] <= playback.started_at:
                break
            if self._listens[earlier].ends_at > playback.started_at:
                on_side.append(self._listens[earlier])
        return on_side[::-1]


def _side_heard(on_side: list[ListenLine], playback: PlaybackLine) -> bool:
    """Whether a track on the side was heard. Every track but the last played
    through to the next one."""
    return any(
        _heard(
            listen,
            playback,
            played_through=listen is not on_side[-1] or listen.ended_side,
        )
        for listen in on_side
    )


def _heard(listen: ListenLine, playback: PlaybackLine, *, played_through: bool) -> bool:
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
        length = listen.ends_at - listen.started_at
        needed = timedelta(0) if played_through else HEARD_AFTER_AT_MOST
    else:
        length = timedelta(milliseconds=listen.duration_ms)
        needed = min(HEARD_SHARE * length, HEARD_AFTER_AT_MOST)
    return length >= HEARD_SHORTEST and end > start and end - start >= needed


def _played(heard_playbacks: list[PlaybackLine]) -> ReleasePlays:
    plays: list[datetime] = []
    sides: dict[str | None, list[datetime]] = {}
    ended_at: datetime | None = None
    for playback in sorted(heard_playbacks, key=lambda playback: playback.started_at):
        if ended_at is None or not _same_play(ended_at, playback.started_at):
            plays.append(playback.started_at)
        sides.setdefault(playback.side or None, []).append(playback.started_at)
        ended_at = playback.ends_at
    return ReleasePlays(
        at=tuple(plays),
        sides={side: tuple(at) for side, at in sides.items()},
        last_ended_at=ended_at,
    )


def _same_play(ended_at: datetime, started_at: datetime) -> bool:
    """Whether a side going on at ``started_at`` is the same play as one that
    ended at ``ended_at``."""
    return started_at - ended_at <= SAME_PLAY


def _told_facts(fact_lines: Iterable[FactLine]) -> ToldFacts:
    shapes: dict[tuple[int, str], datetime] = {}
    groups: dict[str, datetime] = {}
    for fact_line in fact_lines:
        if fact_line.shape:
            key = (fact_line.release_id, fact_line.shape)
            shapes[key] = max(
                fact_line.started_at, shapes.get(key, fact_line.started_at)
            )
        if fact_line.group:
            groups[fact_line.group] = max(
                fact_line.started_at, groups.get(fact_line.group, fact_line.started_at)
            )
    return ToldFacts(shapes=shapes, groups=groups)
