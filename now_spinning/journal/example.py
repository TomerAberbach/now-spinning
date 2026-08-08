"""Examples in the journal's own format.

An ``examples/<name>/data.jsonl`` is a journal: the same reserved keys, the
same entry classes, the same reader. Most of its entries are copied straight
out of a real session's journal — ``collection.release``, ``levels``, and the
``session.started`` header when the session was journaled.

What a journal cannot hold is ground truth. It records what the pipeline
*believed*, and a example has to say what was actually playing, which is a
human judgment: a track the pipeline missed entirely leaves no trace to
recover it from. That is the ``truth.*`` namespace — the only divergence,
and it subclasses :class:`~now_spinning.journal.entries.Entry` so the
format itself never diverges.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..collection.release import Release, as_entry, from_entry
from .entries import CollectionRelease, Entry, Levels, detail, track_label
from .reader import read
from .writer import dumps, line

# How a track's start time was established. Everything but ``extrapolated``
# is measured, but only ``fingerprint`` measures the track it names; the rest
# are worth a second look before a example is trusted.
ANCHORS = (
    "fingerprint",
    "mismatch",
    "boundary",
    "extrapolated",
    "manual",
    "legacy",
)


@dataclass(frozen=True)
class TruthTrackStart(Entry):
    """What was actually playing, from its ``t``.

    ``anchor`` says where the time came from:

    - ``fingerprint`` — an identification named this track and measured how
      far into it the needle was. Time and identity both measured.
    - ``mismatch`` — the audio was fingerprinted but given a title the
      tracklist doesn't have, which is what a hidden or untitled track looks
      like. Time measured, identity from the tracklist order.
    - ``boundary`` — the moment music rose out of the gap before it. Time
      measured, identity from the tracklist order.
    - ``extrapolated`` — tracklist durations run out from the last placed
      track. A guess, left only where the session measured nothing.
    - ``manual`` — someone listened and corrected it.
    - ``legacy`` — carried over from examples built before anchors were
      recorded.

    Only a fingerprint's own measurement may overwrite a reviewed start on
    re-export; nothing worked out around it does.
    """

    kind = "truth.track_start"
    level = logging.DEBUG
    position: str
    anchor: str = "manual"

    def message(self) -> str:
        return f"Truth: {self.position} starts here" + detail(anchor=self.anchor)


@dataclass(frozen=True)
class TruthIdentification(Entry):
    """One answer the identifier gave while a track was playing, as it gave it.

        Real sessions include the identifier's imperfections, and the example
        reproduces them rather than inventing a confident match: the confidence it
    gave,
        the album it named — which is not always the one on the turntable — a
        recording length the tracklist lacks (which the playhead then adopts), a
        title that drops a qualifier, or no match at all. A field left empty
        falls back to the tracklist, so a report that differs in nothing but
        confidence says only that.

        A track asked about three times has three of these, served in the order
        they were given; a track never asked about has none, and a replay that asks
        anyway gets a confident match from the tracklist, which is the one thing
        here that isn't recorded.
    """

    kind = "truth.identification"
    level = logging.DEBUG
    position: str
    title: str | None = None
    album: str | None = None
    duration_ms: int | None = None
    confidence: float | None = None
    matched: bool = True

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
    is in the file before it, and the trace an example carries starts with
    music. A replay left to learn its own floor holds the unlearned default
    through the first side, and reads that side's groove-quiet gaps as the
    needle being lifted.
    """

    kind = "truth.noise_floor"
    level = logging.DEBUG
    dbfs: float

    def message(self) -> str:
        return "Truth: the noise floor stood here" + detail(dbfs=round(self.dbfs, 1))


def playing_at(
    track_starts: list[tuple[float, str]], t: float
) -> tuple[float, str] | None:
    """The track playing at ``t`` and when it started, or None before the first
    one.

    Takes the starts rather than a whole :class:`Example`, so the export that
    is still assembling them can file the identifier's answers against what
    was playing. One of these, not two: a example and a half-built export
    ask the same question.
    """
    playing = None
    for start, position in track_starts:
        if t >= start:
            playing = (start, position)
    return playing


@dataclass
class Example:
    """One example, ready to replay."""

    release: Release
    block_ms: int
    levels: list[float]
    # (start seconds, position), in order.
    track_starts: list[tuple[float, str]]
    anchors: dict[str, str] = field(default_factory=dict)
    # Every answer the identifier gave, each at the moment it gave it.
    identifications: list[tuple[float, TruthIdentification]] = field(
        default_factory=list
    )
    # What the floor had reached before the trace begins. None in an example
    # exported before it was recorded, which replays learning its own.
    noise_floor_dbfs: float | None = None

    @property
    def duration_s(self) -> float:
        return len(self.levels) * self.block_ms / 1000.0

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
    came from: the truth markers land among the level trace at the moments
    they describe. ``header`` carries entries copied verbatim out of the
    source journal (``session.started``), which converted examples lack
    because nothing recorded them.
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
        (
            start_t,
            TruthTrackStart(
                position=position, anchor=example.anchors.get(position, "manual")
            ),
        )
        for start_t, position in example.track_starts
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


def _flatten(traced: list[tuple[int, list[float]]]) -> tuple[int, list[float]]:
    """One trace at one resolution, from entries written at several.

    A session traces idle coarsely, so a journal's ``levels`` entries do not
    all cover the same span per value. Each carries its own ``block_ms``, and
    a coarse level holds for the blocks it stands in for — which is what the
    quiet it was measuring did.
    """
    if not traced:
        return 100, []
    block_ms = min(block for block, _ in traced)
    levels: list[float] = []
    for block, dbfs in traced:
        repeat = max(1, round(block / block_ms))
        for level in dbfs:
            levels.extend([level] * repeat)
    return block_ms, levels


def load(path: str | Path) -> Example:
    """Read an ``examples/<name>/data.jsonl``."""
    release = None
    traced: list[tuple[int, list[float]]] = []
    track_starts: list[tuple[float, str]] = []
    anchors: dict[str, str] = {}
    reports: list[tuple[float, TruthIdentification]] = []
    noise_floor_dbfs: float | None = None

    for raw in read(path):
        kind = raw["kind"]
        if kind == "collection.release":
            release = from_entry(raw)
        elif kind == "levels":
            traced.append((raw["block_ms"], raw["dbfs"]))
        elif kind == "truth.track_start":
            track_starts.append((raw["t"], raw["position"]))
            anchors[raw["position"]] = raw.get("anchor", "manual")
        elif kind == "truth.noise_floor":
            noise_floor_dbfs = raw["dbfs"]
        elif kind == "truth.identification":
            reports.append(
                (
                    raw["t"],
                    TruthIdentification(
                        position=raw["position"],
                        title=raw.get("title"),
                        album=raw.get("album"),
                        duration_ms=raw.get("duration_ms"),
                        # Committed examples predate the confidence rename and
                        # still carry "score"; read both, prefer the new key.
                        confidence=raw.get("confidence", raw.get("score")),
                        matched=raw.get("matched", True),
                    ),
                )
            )

    if release is None:
        raise ValueError(f"{path}: no collection.release entry")
    block_ms, levels = _flatten(traced)
    return Example(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=sorted(track_starts),
        anchors=anchors,
        identifications=sorted(reports, key=lambda pair: pair[0]),
        noise_floor_dbfs=noise_floor_dbfs,
    )
