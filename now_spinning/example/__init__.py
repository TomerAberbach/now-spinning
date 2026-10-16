from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..collection.release import Release, Track, as_entry, releases_in
from ..journal.entries import CollectionRelease, Entry, Levels, detail, track_label
from ..journal.reader import LevelRun, lines, trace
from ..journal.writer import dumps, line


class StartSource(StrEnum):
    FINGERPRINT = "fingerprint"
    """Time and identity measured."""
    UNLISTED = "unlisted"
    """Time measured, but under a title the tracklist lacks."""
    BOUNDARY = "boundary"
    """The music onset after the gap before it."""
    EXTRAPOLATED = "extrapolated"
    """Tracklist durations run out from the last placed."""
    MANUAL = "manual"
    """Someone listened and corrected it."""
    LEGACY = "legacy"
    """From an example written before start sources were recorded."""

    @property
    def reviewed(self) -> bool:
        return self in (StartSource.MANUAL, StartSource.LEGACY)


@dataclass(frozen=True)
class TrackStart:
    t: float
    position: str
    source: StartSource = StartSource.MANUAL


@dataclass(frozen=True)
class TruthIdentification(Entry):
    kind = "truth.identification"
    log_level = logging.DEBUG
    position: str
    title: str | None = None
    release_title: str | None = None
    duration_ms: int | None = None
    confidence: float | None = None
    recognized: bool = True

    def message(self) -> str:
        if not self.recognized:
            return f"Truth: nothing is identified during {self.position}"
        reported = track_label(self.position, self.title or "")
        return f"Truth: identified as {reported}" + detail(
            release_title=self.release_title,
            duration_ms=self.duration_ms,
            confidence=self.confidence,
        )


@dataclass(frozen=True)
class Example:
    release: Release
    block_ms: int
    levels: list[float]
    track_starts: list[TrackStart]
    """In order of t."""
    identifications: list[tuple[float, TruthIdentification]] = field(
        default_factory=list
    )
    noise_floor_dbfs: float | None = None

    def __post_init__(self) -> None:
        lacked = {track_start.position for track_start in self.track_starts} - {
            track.position for track in self.release.tracks
        }
        if lacked:
            raise ValueError(
                f"track starts at {', '.join(sorted(lacked))}, which the tracklist "
                "lacks"
            )

    def truth_identifications_for(self, position: str) -> list[TruthIdentification]:
        return [
            truth_identification
            for _, truth_identification in self.identifications
            if truth_identification.position == position
        ]


def load(path: str | Path) -> Example:
    parsed_lines = list(lines(path))
    release = next(reversed(releases_in(parsed_lines).values()), None)
    runs: list[LevelRun] = []
    track_starts: list[TrackStart] = []
    truth_identifications: list[tuple[float, TruthIdentification]] = []
    noise_floor_dbfs: float | None = None

    for parsed_line in parsed_lines:
        match parsed_line.entry:
            case Levels(block_ms=block_ms, dbfs=dbfs):
                runs.append(LevelRun(parsed_line.t, block_ms, dbfs))
            case TruthTrackStart(position=position, source=source):
                track_starts.append(TrackStart(parsed_line.t, position, source))
            case TruthNoiseFloor(dbfs=dbfs):
                noise_floor_dbfs = dbfs
            case TruthIdentification() as truth_identification:
                truth_identifications.append((parsed_line.t, truth_identification))
            case _:
                pass

    if release is None:
        raise ValueError(f"{path}: no collection.release entry")
    block_ms, levels = trace(runs)
    return Example(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=sorted(track_starts, key=by_t),
        identifications=sorted(truth_identifications, key=lambda pair: pair[0]),
        noise_floor_dbfs=noise_floor_dbfs,
    )


def by_t(track_start: TrackStart) -> float:
    return track_start.t


def playing_at(track_starts: list[TrackStart], t: float) -> TrackStart | None:
    playing_track_start = None
    for track_start in track_starts:
        if t >= track_start.t:
            playing_track_start = track_start
    return playing_track_start


def truth_track(release: Release, position: str) -> Track:
    track = release.track_at(position)
    if track is None:
        raise ValueError(f"the truth starts {position}, which the release lacks")
    return track


def write(
    path: str | Path, example: Example, *, header: list[dict[str, Any]] | None = None
) -> None:
    raw_lines: list[dict[str, Any]] = []
    seq = 0

    def add(entry: Entry, t: float) -> None:
        nonlocal seq
        seq += 1
        raw_lines.append(line(entry, seq=seq, t=t))

    for raw in header or []:
        seq += 1
        raw_lines.append({**raw, "seq": seq})
    add(CollectionRelease(**as_entry(example.release)), 0.0)
    if example.noise_floor_dbfs is not None:
        add(TruthNoiseFloor(dbfs=example.noise_floor_dbfs), 0.0)

    truth_entries: list[tuple[float, Entry]] = [
        (
            track_start.t,
            TruthTrackStart(position=track_start.position, source=track_start.source),
        )
        for track_start in example.track_starts
    ]
    truth_entries += list(example.identifications)
    truth_entries.sort(key=lambda pair: pair[0])

    per_entry = max(1, round(1000 / example.block_ms))
    block_s = example.block_ms / 1000.0
    next_truth = 0
    for index in range(0, len(example.levels), per_entry):
        batch = example.levels[index : index + per_entry]
        t = index * block_s
        while next_truth < len(truth_entries) and truth_entries[next_truth][0] <= t:
            add(truth_entries[next_truth][1], truth_entries[next_truth][0])
            next_truth += 1
        add(Levels(block_ms=example.block_ms, dbfs=tuple(batch)), t)
    for truth_t, entry in truth_entries[next_truth:]:
        add(entry, truth_t)

    Path(path).write_text("\n".join(dumps(raw_line) for raw_line in raw_lines) + "\n")


@dataclass(frozen=True)
class TruthNoiseFloor(Entry):
    kind = "truth.noise_floor"
    log_level = logging.DEBUG
    dbfs: float

    def message(self) -> str:
        return "Truth: the noise floor stood here" + detail(dbfs=round(self.dbfs, 1))


@dataclass(frozen=True)
class TruthTrackStart(Entry):
    kind = "truth.track_start"
    log_level = logging.DEBUG
    position: str
    source: StartSource = StartSource.MANUAL

    def __post_init__(self) -> None:
        # A parsed line holds the value as a string.
        object.__setattr__(self, "source", StartSource(self.source))

    def message(self) -> str:
        return f"Truth: {self.position} starts here" + detail(source=self.source)
