from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from ..collection.release import Release, as_entry, release_of
from ..journal.entries import CollectionRelease, Entry, Levels, detail, track_label
from ..journal.reader import Span, lines, trace
from ..journal.writer import dumps, line


class Anchor(StrEnum):
    FINGERPRINT = "fingerprint"  # time and identity measured
    MISMATCH = "mismatch"  # time measured, but under a title the tracklist lacks
    BOUNDARY = "boundary"  # the music onset after the gap before it
    EXTRAPOLATED = "extrapolated"  # tracklist durations run out from the last placed
    MANUAL = "manual"  # someone listened and corrected it
    LEGACY = "legacy"  # from an example written before anchors were recorded

    @property
    def reviewed(self) -> bool:
        return self in (Anchor.MANUAL, Anchor.LEGACY)

    @property
    def fingerprinted(self) -> bool:
        return self in (Anchor.FINGERPRINT, Anchor.MISMATCH)


@dataclass(frozen=True)
class TruthTrackStart(Entry):
    kind = "truth.track_start"
    level = logging.DEBUG
    position: str
    anchor: Anchor = Anchor.MANUAL

    def __post_init__(self) -> None:
        # A parsed line holds the value as a string.
        object.__setattr__(self, "anchor", Anchor(self.anchor))

    def message(self) -> str:
        return f"Truth: {self.position} starts here" + detail(anchor=self.anchor)


@dataclass(frozen=True)
class TruthIdentification(Entry):
    kind = "truth.identification"
    level = logging.DEBUG
    position: str
    title: str | None = None
    album: str | None = None
    duration_ms: int | None = None
    confidence: float | None = None
    matched: bool = True

    @classmethod
    def upgrade(cls, raw: dict[str, Any]) -> dict[str, Any]:
        if "confidence" in raw or "score" not in raw:
            return raw
        return {**raw, "confidence": raw["score"]}

    def message(self) -> str:
        if not self.matched:
            return f"Truth: nothing is identified during {self.position}"
        reported = track_label(self.position, self.title or "")
        return f"Truth: identified as {reported}" + detail(
            album=self.album, duration_ms=self.duration_ms, confidence=self.confidence
        )


@dataclass(frozen=True)
class TruthNoiseFloor(Entry):
    kind = "truth.noise_floor"
    level = logging.DEBUG
    dbfs: float

    def message(self) -> str:
        return "Truth: the noise floor stood here" + detail(dbfs=round(self.dbfs, 1))


@dataclass(frozen=True)
class TrackStart:
    t: float
    position: str
    anchor: Anchor = Anchor.MANUAL


def by_t(start: TrackStart) -> float:
    return start.t


def playing_at(track_starts: list[TrackStart], t: float) -> TrackStart | None:
    playing = None
    for start in track_starts:
        if t >= start.t:
            playing = start
    return playing


@dataclass
class Example:
    release: Release
    block_ms: int
    levels: list[float]
    track_starts: list[TrackStart]  # in order of t
    identifications: list[tuple[float, TruthIdentification]] = field(
        default_factory=list
    )
    noise_floor_dbfs: float | None = None

    def reports_for(self, position: str) -> list[TruthIdentification]:
        return [
            report for _, report in self.identifications if report.position == position
        ]


def write(
    path: str | Path, example: Example, *, header: list[dict[str, Any]] | None = None
) -> None:
    lines: list[dict[str, Any]] = []
    seq = 0

    def add(entry: Entry, t: float) -> None:
        nonlocal seq
        seq += 1
        lines.append(line(entry, seq=seq, t=t))

    for raw in header or []:
        seq += 1
        lines.append({**raw, "seq": seq})
    add(CollectionRelease(**as_entry(example.release)), 0.0)
    if example.noise_floor_dbfs is not None:
        add(TruthNoiseFloor(dbfs=example.noise_floor_dbfs), 0.0)

    truth: list[tuple[float, Entry]] = [
        (start.t, TruthTrackStart(position=start.position, anchor=start.anchor))
        for start in example.track_starts
    ]
    truth += list(example.identifications)
    truth.sort(key=lambda pair: pair[0])

    per_entry = max(1, round(1000 / example.block_ms))
    block_s = example.block_ms / 1000.0
    next_truth = 0
    for index in range(0, len(example.levels), per_entry):
        batch = example.levels[index : index + per_entry]
        t = index * block_s
        while next_truth < len(truth) and truth[next_truth][0] <= t:
            add(truth[next_truth][1], truth[next_truth][0])
            next_truth += 1
        add(Levels(block_ms=example.block_ms, dbfs=tuple(batch)), t)
    for truth_t, entry in truth[next_truth:]:
        add(entry, truth_t)

    Path(path).write_text("\n".join(dumps(line) for line in lines) + "\n")


def load(path: str | Path) -> Example:
    release = None
    spans: list[Span] = []
    track_starts: list[TrackStart] = []
    reports: list[tuple[float, TruthIdentification]] = []
    noise_floor_dbfs: float | None = None

    for read in lines(path):
        match read.entry:
            case CollectionRelease() as entry:
                release = release_of(entry)
            case Levels(block_ms=block_ms, dbfs=dbfs):
                spans.append(Span(read.t, block_ms, dbfs))
            case TruthTrackStart(position=position, anchor=anchor):
                track_starts.append(TrackStart(read.t, position, anchor))
            case TruthNoiseFloor(dbfs=dbfs):
                noise_floor_dbfs = dbfs
            case TruthIdentification() as entry:
                reports.append((read.t, entry))
            case _:
                pass

    if release is None:
        raise ValueError(f"{path}: no collection.release entry")
    block_ms, levels = trace(spans)
    return Example(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=sorted(track_starts, key=by_t),
        identifications=sorted(reports, key=lambda pair: pair[0]),
        noise_floor_dbfs=noise_floor_dbfs,
    )
