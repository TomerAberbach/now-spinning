"""Two threads reach the cache: a track boundary records an observation on a
worker while the identify task overlays the cache on a thread of its own. There
is no lock, so keep every update here to one attribute store or one list
append.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from statistics import median

from .. import journal
from ..files import as_array, as_object, read_json, write_json
from ..journal import entries
from .release import Release
from .source import AsPublished

# An observed span ends at the detected gap, a few seconds after the music, and
# starts on a play offset with its own noise.
_MISMATCH_TOLERANCE_MS = 10_000

# Odd, so the median is an observation. Bounded, so observations of a pressing
# or a Discogs entry since corrected are outvoted.
_MAX_OBSERVATIONS = 9


@dataclass(frozen=True)
class _Observation:
    observed_ms: int
    at: str
    """ISO 8601, when it was measured."""


def _parse(raw: object) -> dict[str, dict[str, list[_Observation]]]:
    data: dict[str, dict[str, list[_Observation]]] = {}
    for release_id, positions in as_object(raw).items():
        for position, observations in as_object(positions).items():
            parsed: list[_Observation] = []
            for entry in as_array(observations):
                fields = as_object(entry)
                if not isinstance(fields.get("observed_ms"), int):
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
    def __init__(self, path: Path):
        self._path = path
        self._unwritable = False
        self._data = _parse(read_json(path))

    def record(
        self, release_id: int, position: str, observed_ms: int, *, at: datetime
    ) -> None:
        observations = self._data.setdefault(str(release_id), {}).setdefault(
            position, []
        )
        observations.append(_Observation(observed_ms=observed_ms, at=at.isoformat()))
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
        try:
            write_json(self._path, serialized)
        except OSError as error:
            if not self._unwritable:
                journal.write(
                    entries.DurationCacheUnwritable.of(error, path=str(self._path))
                )
            self._unwritable = True
            return
        if self._unwritable:
            journal.write(entries.DurationCacheWritable(path=str(self._path)))
            self._unwritable = False

    def observed_ms(self, release_id: int, position: str) -> int | None:
        observations = self._data.get(str(release_id), {}).get(position, [])
        if not observations:
            return None
        return int(median(o.observed_ms for o in observations))

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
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


@dataclass(frozen=True)
class ReportRow:
    position: str
    title: str
    observed_ms: int
    discogs_ms: int | None


def build_report(
    releases: AsPublished, cache: DurationCache
) -> list[tuple[Release, list[ReportRow]]]:
    report: list[tuple[Release, list[ReportRow]]] = []
    for release in releases:
        rows: list[ReportRow] = []
        for track in release.tracks:
            observed = cache.observed_ms(release.discogs_id, track.position)
            if observed is None:
                continue
            if (
                track.duration_ms is None
                or abs(track.duration_ms - observed) > _MISMATCH_TOLERANCE_MS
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
