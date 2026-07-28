"""Test fixtures in the journal's own format.

An ``examples/<name>/data.jsonl`` is a journal: the same reserved keys, the
same record classes, the same reader. Most of its records are copied straight
out of a real session's journal — ``collection.release``, ``levels``, and the
``session.started`` header when the session was journaled.

What a journal cannot hold is ground truth. It records what the pipeline
*believed*, and a fixture has to say what was actually playing, which is a
human judgment: a track the pipeline missed entirely leaves no trace to
recover it from. That is the ``truth.*`` namespace — the only divergence,
and it subclasses :class:`~record_keeper.journal.records.Record` so the
format itself never diverges.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from ..models import Release, Track
from .reader import read
from .records import CollectionRelease, Levels, Record, _detail, _track
from .writer import dumps, entry

# How a track's start time was established. Only ``fingerprint`` is measured;
# the rest are worth a second look before a fixture is trusted.
ANCHORS = ("fingerprint", "extrapolated", "manual", "legacy")


@dataclass(frozen=True)
class TruthTrackStart(Record):
    """What was actually playing, from the record's ``t``.

    ``anchor`` says where the time came from: ``fingerprint`` from a real
    identification's play offset (measured), ``extrapolated`` from tracklist
    durations across a track nothing identified (a guess), ``manual`` once a
    human has corrected it, ``legacy`` for fixtures built before anchors were
    recorded. Only a ``fingerprint`` may overwrite a reviewed start on
    re-export; a guess never does.
    """

    kind = "truth.track_start"
    level = logging.DEBUG
    position: str
    anchor: str = "manual"

    def message(self) -> str:
        return f"Truth: {self.position} starts here" + _detail(anchor=self.anchor)


@dataclass(frozen=True)
class TruthAcr(Record):
    """What ACR reports for a track, where it differs from the tracklist.

    Real sessions include ACR's imperfections, and the fixture has to
    reproduce them: a recording length the tracklist lacks (which the tracker
    then adopts), or a title that drops a qualifier.
    """

    kind = "truth.acr"
    level = logging.DEBUG
    position: str
    title: str | None = None
    duration_ms: int | None = None
    score: float | None = None

    def message(self) -> str:
        reported = _track(self.position, self.title or "")
        return f"Truth: ACR reports {reported}" + _detail(
            duration_ms=self.duration_ms, score=self.score
        )


@dataclass
class Fixture:
    """One example, ready to replay."""

    release: Release
    block_ms: int
    levels: list[float]
    # (start seconds, position), in order.
    track_starts: list[tuple[float, str]]
    anchors: dict[str, str] = field(default_factory=dict)
    acr_titles: dict[str, str] = field(default_factory=dict)
    acr_durations: dict[str, int] = field(default_factory=dict)
    # Scripted ACR failures. Unlike everything above these are not recorded
    # from a session: a test injects them to exercise the recovery paths, so
    # they are keyed by call number rather than by track.
    acr_scores: dict[int, float] = field(default_factory=dict)
    acr_no_match: set[int] = field(default_factory=set)

    @property
    def duration_s(self) -> float:
        return len(self.levels) * self.block_ms / 1000.0


def write(path, fixture: Fixture, *, header: list[dict] | None = None) -> None:
    """Write an example, in journal order.

    Records are emitted in ``t`` order so the file reads like the session it
    came from: the truth markers land among the level trace at the moments
    they describe. ``header`` carries records copied verbatim out of the
    source journal (``session.started``), which converted examples lack
    because nothing recorded them.
    """
    lines: list[dict] = []
    seq = 0

    def add(record: Record, t: float) -> None:
        nonlocal seq
        seq += 1
        lines.append(entry(record, seq=seq, t=t))

    for raw in header or []:
        seq += 1
        lines.append({**raw, "seq": seq})
    add(CollectionRelease.of(fixture.release), 0.0)
    for position in sorted({*fixture.acr_titles, *fixture.acr_durations}):
        add(
            TruthAcr(
                position=position,
                title=fixture.acr_titles.get(position),
                duration_ms=fixture.acr_durations.get(position),
            ),
            0.0,
        )

    # Truth markers interleave with the level trace they describe.
    starts = sorted(fixture.track_starts)
    per_record = max(1, round(1000 / fixture.block_ms))
    block_s = fixture.block_ms / 1000.0
    next_start = 0
    for index in range(0, len(fixture.levels), per_record):
        batch = fixture.levels[index : index + per_record]
        t = index * block_s
        while next_start < len(starts) and starts[next_start][0] <= t:
            start_t, position = starts[next_start]
            add(
                TruthTrackStart(
                    position=position,
                    anchor=fixture.anchors.get(position, "manual"),
                ),
                start_t,
            )
            next_start += 1
        add(Levels(block_ms=fixture.block_ms, dbfs=tuple(batch)), t)
    for start_t, position in starts[next_start:]:
        add(
            TruthTrackStart(
                position=position, anchor=fixture.anchors.get(position, "manual")
            ),
            start_t,
        )

    Path(path).write_text("\n".join(dumps(line) for line in lines) + "\n")


def load(path) -> Fixture:
    """Read an ``examples/<name>/data.jsonl``."""
    release = None
    block_ms = 100
    levels: list[float] = []
    track_starts: list[tuple[float, str]] = []
    anchors: dict[str, str] = {}
    titles: dict[str, str] = {}
    durations: dict[str, int] = {}

    for line in read(path):
        kind = line["kind"]
        if kind == "collection.release":
            release = Release(
                discogs_id=line["discogs_id"],
                title=line["title"],
                artist=line["artist"],
                tracks=tuple(Track(**t) for t in line["tracklist"]),
                cover_image=line.get("cover_image"),
            )
        elif kind == "levels":
            block_ms = line["block_ms"]
            levels.extend(line["dbfs"])
        elif kind == "truth.track_start":
            track_starts.append((line["t"], line["position"]))
            anchors[line["position"]] = line.get("anchor", "manual")
        elif kind == "truth.acr":
            if line.get("title") is not None:
                titles[line["position"]] = line["title"]
            if line.get("duration_ms") is not None:
                durations[line["position"]] = line["duration_ms"]

    if release is None:
        raise ValueError(f"{path}: no collection.release record")
    return Fixture(
        release=release,
        block_ms=block_ms,
        levels=levels,
        track_starts=sorted(track_starts),
        anchors=anchors,
        acr_titles=titles,
        acr_durations=durations,
    )
