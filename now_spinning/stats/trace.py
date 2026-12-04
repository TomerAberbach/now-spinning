from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ..collection.release import Release, Track, release_of
from ..journal.entries import (
    CollectionRelease,
    Levels,
    PlayheadAssumed,
    PlayheadReset,
    PlayheadResume,
    PlayheadSeeded,
    TurntableTransitioned,
)
from ..journal.reader import LevelRun, lay
from ..journal.reader import lines as journal_lines


@dataclass(frozen=True)
class TraceLine:
    levels: tuple[float, ...]
    """The track's level a second at a time, from 0 at the record's quietest
    to 1 at its loudest."""
    start: float
    end: float
    """The fractions of the track's duration the levels span, flat either side:
    past 0 where the needle was dropped into the track, short of 1 where it
    left before the end."""


MIN_TRACK_S = 30.0
"""Shorter stretches of music are a needle settling or a run-out's click."""


class Traced(NamedTuple):
    release: Release
    tracks: tuple[Track, ...]
    """Of the sides heard, in tracklist order."""
    lines: tuple[TraceLine | None, ...]
    """A track each, and None for a track unheard."""
    share_heard: float
    """The share of the record's tracklist heard, a track heard in part
    counting for the part of its line drawn."""


def traced(path: Path) -> Traced | None:
    """The tracks one journal heard. None where it holds no track heard.

    A stretch is the time the turntable spent in playing, from a resume to
    the silence after it, and the playhead's entries place each stretch in the
    tracklist. A track heard across several stretches, either side of a quiet
    passage, is one line."""
    played = _read_played(path)
    if played is None:
        return None
    heard = _heard(played)
    release = played.release
    sides = {track.side for track in release.tracks if track.position in heard}
    tracks = [track for track in release.tracks if track.side in sides]
    if not tracks:
        return None
    lines = _lines(tracks, heard)
    drawn = sum(line.end - line.start for line in lines if line is not None)
    return Traced(release, tuple(tracks), lines, drawn / len(release.tracks))


class _Played(NamedTuple):
    release: Release
    """The release the playhead was last on."""
    began: float
    """Where the journal's first block begins."""
    block_ms: int
    """The shortest block in the journal."""
    runs: list[LevelRun]
    """The runs heard while playing, and the one on either side."""
    stretches: list[tuple[float, float]]
    """Each long enough to be music."""
    timeline: _Timeline


def _read_played(path: Path) -> _Played | None:
    """None where the journal cannot be read or the playhead was on no release
    it lists."""
    began = math.inf
    block_ms: int | None = None
    # A process can sit idle for weeks in one journal, so the levels heard
    # outside playing are dropped as they are read.
    runs: list[LevelRun] = []
    last_run: LevelRun | None = None
    keeping_until: float | None = None
    stretches: list[tuple[float, float]] = []
    timeline = _Timeline()
    releases: dict[int, Release] = {}
    playing_since: float | None = None
    playing_from = -math.inf
    try:
        for line in journal_lines(path):
            match line.entry:
                case Levels() as entry:
                    run = LevelRun.ending_at(line.t, entry.block_ms, entry.dbfs)
                    began = min(began, run.start_t)
                    block_ms = min(block_ms or entry.block_ms, entry.block_ms)
                    if playing_since is not None or keeping_until is not None:
                        runs.append(run)
                    if keeping_until is not None and run.start_t >= keeping_until:
                        keeping_until = None
                    last_run = run
                case TurntableTransitioned(to_state="playing"):
                    playing_since = playing_from = line.t
                    if last_run is not None and (not runs or runs[-1] != last_run):
                        runs.append(last_run)
                case TurntableTransitioned() if playing_since is not None:
                    if line.t - playing_since >= MIN_TRACK_S:
                        stretches.append((playing_since, line.t))
                    playing_since = None
                    keeping_until = line.t
                case CollectionRelease() as entry:
                    release = release_of(entry)
                    releases[release.discogs_id] = release
                case PlayheadSeeded(
                    release_id=release_id, position=position, started_t=started_t
                ):
                    # A needle dropped inside a track seeds a start before
                    # the drop, inside whatever played before it, so the
                    # track is placed from the drop, that far into it.
                    since = max(started_t, playing_from)
                    timeline.set(since, (release_id, position), since - started_t)
                case PlayheadResume(release_id=int(release_id), position=str(position)):
                    timeline.set(line.t, (release_id, position))
                case PlayheadAssumed() as entry:
                    timeline.set(entry.started_t, (entry.release_id, entry.position))
                case PlayheadResume() | PlayheadReset():
                    timeline.set(line.t, None)
                case _:
                    pass
    except (OSError, TypeError, ValueError):
        return None
    release_id = timeline.last_release_id
    if release_id is None or (release := releases.get(release_id)) is None:
        return None
    return _Played(release, began, block_ms or 100, runs, stretches, timeline)


class _TrackHeard(NamedTuple):
    seconds: list[float]
    offset_s: float
    """How far into the track the first of it heard began."""


def _heard(played: _Played) -> dict[str, _TrackHeard]:
    """Each track of the release heard for long enough, by position, its
    pieces joined in the order played."""
    if not played.runs:
        return {}
    # The time base counts from the process's start, so the blocks are counted
    # from the journal's first rather than from there.
    runs = [
        LevelRun(run.start_t - played.began, run.block_ms, run.dbfs)
        for run in played.runs
    ]
    blocks_a_second = 1000 / played.block_ms

    def block_at(t: float) -> int:
        return round((t - played.began) * blocks_a_second)

    # How far into each track its first piece began, and its block levels.
    block_levels: dict[str, tuple[float, list[float]]] = {}
    for piece in played.timeline.pieces(played.stretches):
        release_id, position = piece.on
        if release_id != played.release.discogs_id:
            continue
        _, track_levels = block_levels.setdefault(position, (piece.offset_s, []))
        track_levels += lay(
            runs, played.block_ms, range(block_at(piece.start), block_at(piece.end))
        )
    per_second = max(1, round(blocks_a_second))
    return {
        position: _TrackHeard(seconds, offset_s)
        for position, (offset_s, track_levels) in block_levels.items()
        if len(seconds := _seconds(track_levels, per_second)) >= MIN_TRACK_S
    }


def _lines(
    tracks: Sequence[Track], heard: Mapping[str, _TrackHeard]
) -> tuple[TraceLine | None, ...]:
    """A line for each track heard, scaled to the record's levels and placed
    in the track's duration, and None for each track unheard."""
    scaled = _scaled(
        {position: track_heard.seconds for position, track_heard in heard.items()}
    )
    return tuple(
        None
        if (track_heard := heard.get(track.position)) is None
        else TraceLine(
            scaled[track.position],
            *_span(
                track_heard.offset_s,
                len(track_heard.seconds),
                len(scaled[track.position]),
                track.duration_ms,
            ),
        )
        for track in tracks
    )


_OnTrack = tuple[int, str] | None
"""The release id and position of the track the playhead is on, or None for
none."""


class _Change(NamedTuple):
    since: float
    on: _OnTrack
    offset_s: float
    """How far into the track ``since`` is."""


class _Piece(NamedTuple):
    on: tuple[int, str]
    start: float
    end: float
    offset_s: float
    """How far into the track the piece starts."""


class _Timeline:
    """Which track the playhead was on from when, as its entries record it.
    An entry is in force from its moment on and replaces what an earlier entry
    said of the time after it: a seed corrects a track from the start it
    names, which can be before the resume that guessed otherwise."""

    def __init__(self) -> None:
        self._changes: list[_Change] = []

    @property
    def last_release_id(self) -> int | None:
        return next(
            (change.on[0] for change in reversed(self._changes) if change.on), None
        )

    def set(self, since: float, on: _OnTrack, offset_s: float = 0.0) -> None:
        while self._changes and self._changes[-1].since >= since:
            self._changes.pop()
        self._changes.append(_Change(since, on, offset_s))

    def pieces(self, stretches: Iterable[tuple[float, float]]) -> Iterator[_Piece]:
        """Each stretch cut where the playhead moved to another track with no
        gap between, a piece for each track it was on. The part of a stretch
        before the playhead was on a track is left out."""
        for start, end in stretches:
            on: _OnTrack = None
            cut, offset_s = start, 0.0
            for change in self._changes:
                if change.since >= end:
                    break
                if change.since <= start:
                    on, offset_s = change.on, change.offset_s + start - change.since
                    continue
                if on is not None:
                    yield _Piece(on, cut, change.since, offset_s)
                on, cut, offset_s = change.on, change.since, change.offset_s
            if on is not None:
                yield _Piece(on, cut, end, offset_s)


def _seconds(levels: list[float], per_second: int) -> list[float]:
    """The level of each second, the mean of the seconds around it, so the
    line follows the music's rise and fall rather than each beat."""
    seconds = [
        sum(levels[at : at + per_second]) / per_second
        for at in range(0, len(levels) - per_second + 1, per_second)
    ]
    reach = _SMOOTHING_S // 2
    around = (
        seconds[max(0, at - reach) : at + reach + 1] for at in range(len(seconds))
    )
    return [sum(window) / len(window) for window in around]


_SMOOTHING_S = 7


def _scaled(lines: Mapping[str, list[float]]) -> dict[str, tuple[float, ...]]:
    """From 0 at the quietest twentieth of the record's seconds to 1 at its
    loudest, so a quiet record rises as far as a loud one, each line without
    the quiet at either end of it. The turntable stays in playing a few
    seconds into the silence after a track, and a line that fell to nothing
    there would end in a cliff."""
    ordered_levels = sorted(level for line in lines.values() for level in line)
    low = ordered_levels[len(ordered_levels) // 20]
    span = max(ordered_levels[-1] - low, 1.0)
    return {
        key: tuple(
            _without_quiet_ends(
                [round(min(1.0, max(0.0, (level - low) / span)), 3) for level in line]
            )
        )
        for key, line in lines.items()
    }


def _without_quiet_ends(line: list[float]) -> list[float]:
    loud = [at for at, level in enumerate(line) if level >= QUIET]
    return line[loud[0] : loud[-1] + 1] if loud else line


QUIET = 0.15
"""Of the record's range, below which a second at a line's end is trimmed."""


def _span(
    offset_s: float, heard_s: int, drawn_s: int, duration_ms: int | None
) -> tuple[float, float]:
    """Where in the track's duration its line runs, as fractions of the width.
    An end heard to within ``COMPLETE_S`` of the track's is drawn at it, and a
    track of no known duration spans the width."""
    if duration_ms is None:
        return 0.0, 1.0
    duration_s = duration_ms / 1000
    start = 0.0 if offset_s <= COMPLETE_S else min(offset_s / duration_s, 1.0)
    if offset_s + heard_s >= duration_s - COMPLETE_S:
        return round(start, 3), 1.0
    return round(start, 3), round(min(start + drawn_s / duration_s, 1.0), 3)


COMPLETE_S = 20.0
"""How far from either end of its duration a track may be heard from and to and
still be drawn from or to that end: a fade into the gap ends the stretch early,
and a published duration can be seconds off the pressing's."""
