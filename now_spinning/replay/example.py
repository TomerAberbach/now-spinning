"""Examples in the journal's own format.

An ``examples/<name>/data.jsonl`` is a journal: the same reserved keys, the
same entry classes, the same reader. Most of its entries are copied straight
out of a real session's journal: ``collection.release``, ``levels``, and the
``session.started`` header when the session was journaled.

What a journal cannot hold is ground truth. It records what the pipeline
believed, and an example has to say what was actually playing, which is a
human judgment: a track the pipeline missed entirely leaves no trace to
recover it from. That is the ``truth.*`` namespace, the only divergence,
and it subclasses :class:`~now_spinning.journal.entries.Entry` so the
format itself never diverges.

This is the replay's fixture format, so it is in the replay package. The
journal package imports nothing of ours, and a ``Release`` is ours.
"""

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
    """Where a track start's time came from.

    Written to the example as its value, so an example reads the same
    whether it was written before or after the anchors were named.
    """

    # An identification named this track and measured how far into it the
    # needle was. Time and identity both measured.
    FINGERPRINT = "fingerprint"
    # The audio was fingerprinted but given a title the tracklist lacks,
    # which is what a hidden or untitled track looks like. Time measured,
    # identity from the tracklist order.
    MISMATCH = "mismatch"
    # The moment music rose out of the gap before it. Time measured,
    # identity from the tracklist order.
    BOUNDARY = "boundary"
    # Tracklist durations run out from the last placed track. A guess, left
    # only where the session measured nothing.
    EXTRAPOLATED = "extrapolated"
    # Someone listened and corrected it.
    MANUAL = "manual"
    # Copied from an example built before anchors were recorded.
    LEGACY = "legacy"

    @property
    def reviewed(self) -> bool:
        """Whether a person is answerable for the start. A re-export's guess
        must never overwrite one, however the guess was arrived at."""
        return self in (Anchor.MANUAL, Anchor.LEGACY)

    @property
    def fingerprinted(self) -> bool:
        """Whether a fingerprint measured the start itself, rather than the
        tracklist order or the durations working it out around one."""
        return self in (Anchor.FINGERPRINT, Anchor.MISMATCH)


@dataclass(frozen=True)
class TruthTrackStart(Entry):
    """What was actually playing, from its ``t``.

    Only a fingerprint's own measurement may overwrite a reviewed start on
    re-export; nothing worked out around it does.
    """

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
    """One answer the identifier gave while a track was playing, as it gave it.

    Real sessions include the identifier's imperfections, and the example
    reproduces them rather than inventing a confident match: the confidence
    it gave, the album it named (which is not always the one on the
    turntable), a recording length the tracklist lacks (which the playhead
    then adopts), a title that drops a qualifier, or no match at all. A field
    left empty falls back to the tracklist, so a report that differs in
    nothing but confidence says only that.

    A track asked about three times has three of these, served in the order
    they were given. A track never asked about has none, and a replay that
    asks anyway gets a confident match from the tracklist, which is the one
    thing here that isn't recorded.
    """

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
        # Examples written before the confidence rename contain "score".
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
    """The noise floor the session had learned when the trace begins.

    A journal opens on a needle drop, so the idle the floor was learned over
    is in the file before it, and the trace an example holds starts with
    music. A replay left to learn its own floor holds the unlearned default
    through the first side, and reads that side's groove-quiet gaps as the
    needle being lifted.
    """

    kind = "truth.noise_floor"
    level = logging.DEBUG
    dbfs: float

    def message(self) -> str:
        return "Truth: the noise floor stood here" + detail(dbfs=round(self.dbfs, 1))


@dataclass(frozen=True)
class TrackStart:
    """When a track began, and what the time rests on.

    A start written by hand is a reviewed one, which is what the default
    anchor records.
    """

    t: float
    position: str
    anchor: Anchor = Anchor.MANUAL


def by_t(start: TrackStart) -> float:
    return start.t


def playing_at(track_starts: list[TrackStart], t: float) -> TrackStart | None:
    """The track playing at ``t``, or None before the first one.

    Takes the starts rather than a whole :class:`Example`, so the export that
    is still assembling them can file the identifier's answers against what
    was playing. One of these, not two: an example and a half-built export
    ask the same question.
    """
    playing = None
    for start in track_starts:
        if t >= start.t:
            playing = start
    return playing


@dataclass
class Example:
    """One example, ready to replay."""

    release: Release
    block_ms: int
    levels: list[float]
    # In order of when each track began.
    track_starts: list[TrackStart]
    # Every answer the identifier gave, each at the moment it gave it.
    identifications: list[tuple[float, TruthIdentification]] = field(
        default_factory=list
    )
    # What the floor had reached before the trace begins. None in an example
    # exported before it was recorded, which replays learning its own.
    noise_floor_dbfs: float | None = None

    def reports_for(self, position: str) -> list[TruthIdentification]:
        """What the identifier said while ``position`` played, in order."""
        return [
            report for _, report in self.identifications if report.position == position
        ]


def write(
    path: str | Path, example: Example, *, header: list[dict[str, Any]] | None = None
) -> None:
    """Write an example, in journal order.

    Entries are emitted in ``t`` order so the file reads like the session it
    came from: the truth markers are placed among the level trace at the moments
    they describe. A ``levels`` entry is stamped with its first block's
    ``t``, which is what ``load`` lays it out from. ``header`` holds
    entries copied verbatim out of the source journal (``session.started``),
    which converted examples lack because nothing recorded them.
    """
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

    # Truth markers interleave with the level trace they describe.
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
    """Read an ``examples/<name>/data.jsonl``."""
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
