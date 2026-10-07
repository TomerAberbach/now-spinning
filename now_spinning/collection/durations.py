"""Two threads reach the cache: a track boundary records an observation on a
worker while the identify task overlays the cache on a thread of its own. There
is no lock, so keep every update here to one attribute store or one list
append.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from statistics import median

from ..files import CacheFile, as_array, as_object
from ..playback import clock_text
from .release import Release, Track
from .source import AsPublished


def duration_cache_path(cache_dir: Path) -> Path:
    return cache_dir / "durations.json"


class DurationCache:
    def __init__(self, path: Path):
        self._file = CacheFile(path)
        self._observations_by_release = _parse(self._file.read())

    def record(self, release_id: int, position: str, observed_ms: int) -> None:
        positions = self._observations_by_release.setdefault(str(release_id), {})
        observation = _Observation(observed_ms=observed_ms)
        # A new list stored once, because the median may be reading the old one.
        positions[position] = [*positions.get(position, []), observation][
            -_MAX_OBSERVATIONS:
        ]
        self._save()

    def _save(self) -> None:
        serialized = {
            release_id: {
                position: [asdict(observation) for observation in observations]
                for position, observations in positions.items()
            }
            for release_id, positions in self._observations_by_release.items()
        }
        self._file.write(serialized)

    def overlay(self, releases: Sequence[Release]) -> list[Release]:
        """An observation fills a duration Discogs lacks, and observations
        enough to outvote one bad span replace one they contradict: they
        measured this pressing."""
        overlaid_releases: list[Release] = []
        for release in releases:
            tracks = tuple(
                replace(track, duration_ms=observed_ms)
                if (observed_ms := self._overriding_ms(release.discogs_id, track))
                is not None
                else track
                for track in release.tracks
            )
            overlaid_releases.append(
                replace(release, tracks=tracks) if tracks != release.tracks else release
            )
        return overlaid_releases

    def _overriding_ms(self, release_id: int, track: Track) -> int | None:
        observations = self._observations(release_id, track.position)
        observed_ms = _median_ms(observations)
        if observed_ms is None or track.duration_ms is None:
            return observed_ms
        if len(observations) < _MIN_OBSERVATIONS_TO_CONTRADICT:
            return None
        if abs(observed_ms - track.duration_ms) <= (
            track.duration_ms * _CONTRADICTION_FRACTION
        ):
            return None
        return observed_ms

    def observed_ms(self, release_id: int, position: str) -> int | None:
        return _median_ms(self._observations(release_id, position))

    def _observations(self, release_id: int, position: str) -> list[_Observation]:
        return self._observations_by_release.get(str(release_id), {}).get(position, [])


def _median_ms(observations: list[_Observation]) -> int | None:
    if not observations:
        return None
    return int(median(observation.observed_ms for observation in observations))


_MIN_OBSERVATIONS_TO_CONTRADICT = 3
"""Three, so the median stands on two agreeing spans and one bad span cannot move a
duration Discogs vouches for."""

_CONTRADICTION_FRACTION = 0.05
"""Within it, an observation is the published duration measured from a fingerprint
offset and a detected gap, each a second or two off."""


@dataclass(frozen=True)
class _Observation:
    observed_ms: int


def _parse(raw: object) -> dict[str, dict[str, list[_Observation]]]:
    observations_by_release: dict[str, dict[str, list[_Observation]]] = {}
    for release_id, positions in as_object(raw).items():
        for position, raw_observations in as_object(positions).items():
            observations: list[_Observation] = []
            for entry in as_array(raw_observations):
                fields = as_object(entry)
                if not isinstance(fields.get("observed_ms"), int):
                    continue
                observations.append(_Observation(observed_ms=fields["observed_ms"]))
            if observations:
                observations_by_release.setdefault(release_id, {})[position] = (
                    observations[-_MAX_OBSERVATIONS:]
                )
    return observations_by_release


_MAX_OBSERVATIONS = 9
"""Bounded, so observations of a pressing or a Discogs entry since corrected are
outvoted. Below the bound the count can be even, and the median is then the mean of
the middle two."""


@dataclass(frozen=True)
class ReportRow:
    position: str
    title: str
    observed_ms: int
    discogs_ms: int | None


def build_report(
    published: AsPublished, duration_cache: DurationCache
) -> list[tuple[Release, list[ReportRow]]]:
    report: list[tuple[Release, list[ReportRow]]] = []
    for release in published:
        rows: list[ReportRow] = []
        for track in release.tracks:
            observed_ms = duration_cache.observed_ms(release.discogs_id, track.position)
            if observed_ms is None:
                continue
            if (
                track.duration_ms is None
                or abs(track.duration_ms - observed_ms) > _MISMATCH_TOLERANCE_MS
            ):
                rows.append(
                    ReportRow(
                        position=track.position,
                        title=track.title,
                        observed_ms=observed_ms,
                        discogs_ms=track.duration_ms,
                    )
                )
        if rows:
            report.append((release, rows))
    return report


_MISMATCH_TOLERANCE_MS = 10_000
"""An observed span ends at the detected gap, a few seconds after the music, and starts
on a play offset with its own noise."""


def format_report(report: list[tuple[Release, list[ReportRow]]]) -> str:
    if not report:
        return "All observed durations agree with Discogs."
    lines: list[str] = []
    for release, rows in report:
        lines.append(f"{release.artist} — {release.title} ({release.discogs_id})")
        for row in rows:
            if row.discogs_ms is None:
                kind, discogs = "missing on Discogs", "—"
            else:
                kind, discogs = "mismatch", clock_text(row.discogs_ms)
            lines.append(
                f"  {row.position:4} {row.title:32} "
                f"observed {clock_text(row.observed_ms):>6}  "
                f"Discogs {discogs:>6}  {kind}"
            )
    tracks = sum(len(rows) for _, rows in report)
    lines.append(f"{len(report)} release(s), {tracks} track(s) to fix on Discogs")
    return "\n".join(lines)
