"""Observed track durations: cache, overlay, and mismatch report.

Discogs tracklists often lack durations or list a different edit's; a
played session measures the real thing (a fingerprint-anchored track start
to the gap that ended it). Observations accumulate in a JSON cache, fill
duration-less tracks on the next play of the same release, and surface as
a report so the Discogs entries can be corrected at the source. Where
Discogs *does* list a duration it stays authoritative for the timing
model; the report only makes the disagreement visible.

Two threads reach this, and the argument that they may is worth stating
because nothing enforces it. The analysis loop reads ``releases`` and
``generation``; the identify task matches against the overlaid view on a
thread of its own; and a duration observed at a track boundary is written on
a worker. Every one of those crosses on a single attribute store — the
``(generation, view)`` pair, the cache's ``_data`` mapping — so a reader sees
either the old value whole or the new one, never half of each. Rebuilding
the overlay produces a new ``InMemoryCollection`` and assigns it, rather than
editing the one a match is scanning. Anything added here has to hold to that:
compound updates need a lock, and there isn't one.
"""

from __future__ import annotations

import asyncio
import json
import traceback
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any, Self, cast

from .. import journal
from ..files import write_json
from ..identify.identification import Identification
from ..journal import records
from ..thread import to_thread
from .collection import Collection, InMemoryCollection, Match
from .discogs import AsPublished
from .release import Release, TrackRef

if TYPE_CHECKING:
    from types import TracebackType

# Observed spans end at the detected gap, which trails the music by up to a
# few seconds, and start anchors carry play-offset noise; only a larger
# disagreement with Discogs is worth reporting.
MISMATCH_TOLERANCE_MS = 10_000

# Observations kept per track, newest last. A median wants a handful, not a
# running log of every play the record has ever had: unbounded, a favourite
# album's entry grows for as long as the program runs, and observations from
# a pressing or a Discogs entry since corrected outvote current ones forever.
# Odd, so the median is an observation rather than the mean of two.
_MAX_OBSERVATIONS = 9


@dataclass(frozen=True)
class _Observation:
    observed_ms: int
    at: str  # ISO timestamp of the session that measured it


def _mapping(value: object) -> dict[str, Any] | None:
    """A JSON object as a string-keyed mapping; None for anything else."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else None


def _parse(raw: object) -> dict[str, dict[str, list[_Observation]]]:
    """Parse the cache file, dropping malformed entries."""
    cached = _mapping(raw)
    if cached is None:
        return {}
    data: dict[str, dict[str, list[_Observation]]] = {}
    for release_id, positions in cached.items():
        tracks = _mapping(positions)
        if tracks is None:
            continue
        for position, observations in tracks.items():
            if not isinstance(observations, list):
                continue
            parsed: list[_Observation] = []
            for entry in cast("list[Any]", observations):
                fields = _mapping(entry)
                if fields is None or not isinstance(fields.get("observed_ms"), int):
                    continue
                parsed.append(
                    _Observation(
                        observed_ms=fields["observed_ms"],
                        at=str(fields.get("at", "")),
                    )
                )
            if parsed:
                data.setdefault(release_id, {})[position] = parsed[-_MAX_OBSERVATIONS:]
    return data


class DurationCache:
    """Per-track duration observations, persisted as JSON."""

    def __init__(self, path: Path):
        self._path = path
        self._unwritable = False  # whether the last save failed
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None
        self._data = _parse(raw)

    def record(self, release_id: int, position: str, observed_ms: int) -> None:
        observations = self._data.setdefault(str(release_id), {}).setdefault(
            position, []
        )
        observations.append(
            _Observation(observed_ms=observed_ms, at=datetime.now(UTC).isoformat())
        )
        del observations[:-_MAX_OBSERVATIONS]
        self._save()

    def _save(self) -> None:
        serialized = {
            release_id: {
                position: [asdict(o) for o in observations]
                for position, observations in positions.items()
            }
            for release_id, positions in self._data.items()
        }
        # An SD card gone read-only is how a Pi's storage usually ends, and it
        # would otherwise raise from a track boundary, through the analysis
        # loop, and out of the program. Measuring durations is an optimization;
        # it may not cost the session that was playing.
        try:
            write_json(self._path, serialized)
        except OSError as error:
            if not self._unwritable:
                journal.write(
                    records.DurationCacheUnwritable(
                        path=str(self._path),
                        error=repr(error),
                        traceback=traceback.format_exc(),
                    )
                )
            self._unwritable = True
            return
        if self._unwritable:
            journal.write(records.DurationCacheWritable(path=str(self._path)))
            self._unwritable = False

    def observed_ms(self, release_id: int, position: str) -> int | None:
        """Consensus (median) of the recorded observations, or ``None``."""
        observations = self._data.get(str(release_id), {}).get(position, [])
        if not observations:
            return None
        return int(median(o.observed_ms for o in observations))

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
        """Fill duration-less tracks from observations.

        Only blanks are filled: a Discogs-listed duration stays
        authoritative, so a bad observation can't silently degrade tracking.
        The report is where disagreements surface.
        """
        result: list[Release] = []
        for release in releases:
            tracks = tuple(
                replace(t, duration_ms=observed)
                if t.duration_ms is None
                and (observed := self.observed_ms(release.discogs_id, t.position))
                is not None
                else t
                for t in release.tracks
            )
            result.append(
                replace(release, tracks=tracks) if tracks != release.tracks else release
            )
        return result


class TimedCollection(Collection):
    """A collection read through the durations sessions have measured.

    Discogs leaves durations blank often enough that the timing model would be
    disarmed across whole records; a played session measures the real thing.
    The fills are applied to the releases matching runs *against*, not to the
    match afterwards, because ties break by how close a track's duration sits
    to the identified recording's length.

    The overlaid view is rebuilt when the collection beneath is replaced, and
    only then: an observation reaches the tracklists at the next refresh pass,
    never mid-side, so a duration measured under the record now playing cannot
    arm the timing model beneath it.
    """

    def __init__(self, collection: Collection, cache: DurationCache):
        self._collection = collection
        self._cache = cache
        # The generation the view was built from, paired with the view. One
        # tuple, so a rebuild is a single store and a reader never sees a
        # fresh generation beside a stale view.
        self._view = (collection.generation, self._overlaid())
        # The observation being written out. Held so the task isn't collected
        # mid-write, and so each write waits for the one before it rather than
        # racing it through the same file.
        self._write: asyncio.Task[None] | None = None

    def _overlaid(self) -> InMemoryCollection:
        return InMemoryCollection(self._cache.overlay(self._collection.releases))

    def _current(self) -> InMemoryCollection:
        generation, view = self._view
        if self._collection.generation != generation:
            view = self._overlaid()
            self._view = (self._collection.generation, view)
        return view

    @property
    def releases(self) -> Sequence[Release]:
        return self._current().releases

    @property
    def generation(self) -> int:
        return self._collection.generation

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: TrackRef | None = None,
    ) -> Match | None:
        return self._current().match(ident, threshold, prefer=prefer)

    def request_additions(self) -> int | None:
        return self._collection.request_additions()

    def request_full_refresh(self) -> None:
        self._collection.request_full_refresh()

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        """Cache a measured duration without waiting for the disk.

        The write rewrites the whole cache and fsyncs it, which is not
        something a track boundary should stop to do.
        """
        journal.write(
            records.DurationObserved(
                release_id=release_id, position=position, observed_ms=observed_ms
            )
        )
        previous, cache = self._write, self._cache

        async def write() -> None:
            if previous is not None:
                await asyncio.gather(previous, return_exceptions=True)
            await to_thread(cache.record, release_id, position, observed_ms)

        self._write = asyncio.create_task(write(), name="durations")

    async def __aenter__(self) -> Self:
        await self._collection.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        write, self._write = self._write, None
        if write is not None:
            # A duration measured seconds before a shutdown is still worth
            # keeping, and the write is one small file.
            await asyncio.gather(write, return_exceptions=True)
        await self._collection.__aexit__(exc_type, exc_value, traceback)


@dataclass(frozen=True)
class ReportRow:
    position: str
    title: str
    observed_ms: int
    discogs_ms: int | None  # None: Discogs lists no duration at all


def build_report(
    releases: AsPublished,
    cache: DurationCache,
    *,
    tolerance_ms: int = MISMATCH_TOLERANCE_MS,
) -> list[tuple[Release, list[ReportRow]]]:
    """Tracks whose observed duration is missing from or contradicts Discogs.

    Against the published tracklists rather than the overlaid ones: a blank
    an observation already filled in would read as agreement, which is the
    disagreement this exists to surface.
    """
    report: list[tuple[Release, list[ReportRow]]] = []
    for release in releases:
        rows: list[ReportRow] = []
        for track in release.tracks:
            observed = cache.observed_ms(release.discogs_id, track.position)
            if observed is None:
                continue
            if (
                track.duration_ms is None
                or abs(track.duration_ms - observed) > tolerance_ms
            ):
                rows.append(
                    ReportRow(
                        position=track.position,
                        title=track.title,
                        observed_ms=observed,
                        discogs_ms=track.duration_ms,
                    )
                )
        if rows:
            report.append((release, rows))
    return report


def _mmss(ms: int | None) -> str:
    if ms is None:
        return "—"
    seconds = round(ms / 1000)
    return f"{seconds // 60}:{seconds % 60:02d}"


def format_report(report: list[tuple[Release, list[ReportRow]]]) -> str:
    if not report:
        return "All observed durations agree with Discogs."
    lines: list[str] = []
    for release, rows in report:
        lines.append(f"{release.artist} — {release.title} ({release.discogs_id})")
        for row in rows:
            kind = "missing on Discogs" if row.discogs_ms is None else "mismatch"
            lines.append(
                f"  {row.position:4} {row.title:32} "
                f"observed {_mmss(row.observed_ms):>6}  "
                f"Discogs {_mmss(row.discogs_ms):>6}  {kind}"
            )
    tracks = sum(len(rows) for _, rows in report)
    lines.append(f"{len(report)} release(s), {tracks} track(s) to fix on Discogs")
    return "\n".join(lines)
