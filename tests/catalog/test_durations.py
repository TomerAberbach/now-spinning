"""Observed track durations: cache, overlay, report, and session capture."""

import json
from pathlib import Path
from typing import Any

import pytest

from record_keeper.catalog.durations import (
    DurationCache,
    build_report,
    format_report,
)
from record_keeper.journal import fixture
from record_keeper.models import Release, Track
from tests.paths import EXAMPLES
from tests.replay import simulate

RELEASE = Release(
    discogs_id=7,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", side="A", index=1, title="One", duration_ms=200_000),
        Track(position="A2", side="A", index=2, title="Two", duration_ms=None),
    ),
)


def test_observations_persist_and_median_wins(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    cache = DurationCache(path)
    cache.record(7, "A2", 180_000)
    cache.record(7, "A2", 300_000)  # a bad session
    cache.record(7, "A2", 182_000)

    reloaded = DurationCache(path)

    assert reloaded.observed_ms(7, "A2") == 182_000
    assert reloaded.observed_ms(7, "A1") is None


def test_overlay_fills_only_missing_durations(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(7, "A1", 500_000)  # disagrees with Discogs
    cache.record(7, "A2", 180_000)  # Discogs has none

    [overlaid] = cache.overlay([RELEASE])

    assert overlaid.tracks[0].duration_ms == 200_000  # Discogs stays authoritative
    assert overlaid.tracks[1].duration_ms == 180_000


def test_report_lists_missing_and_mismatched_only(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(7, "A1", 202_000)  # within tolerance: agreement
    cache.record(7, "A2", 180_000)  # missing on Discogs

    report = build_report([RELEASE], cache)

    [(release, rows)] = report
    assert release.discogs_id == 7
    assert [(r.position, r.discogs_ms) for r in rows] == [("A2", None)]

    cache.record(7, "A1", 90_000)
    cache.record(7, "A1", 90_000)  # median now far off Discogs
    [(release, rows)] = build_report([RELEASE], cache)
    assert [r.position for r in rows] == ["A1", "A2"]


def test_format_report_smoke(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    assert "agree" in format_report(build_report([RELEASE], cache))

    cache.record(7, "A2", 181_000)
    text = format_report(build_report([RELEASE], cache))
    assert "A2" in text and "3:01" in text and "missing" in text


def test_corrupt_cache_file_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    path.write_text("not json")

    assert DurationCache(path).observed_ms(7, "A1") is None


async def test_kind_of_blue_session_yields_observed_durations(tmp_path: Path) -> None:
    # End-to-end: the recorded session must observe every gap/segue-bounded
    # track close to its true length, and skip the sides' last tracks,
    # whose run-out anchors under-measure deep fades.
    example = fixture.load(EXAMPLES / "kind-of-blue/data.jsonl")
    cache = DurationCache(tmp_path / "durations.json")

    await simulate(example, durations=cache)

    release_id = example.release.discogs_id

    def observed(position: str) -> int:
        measured = cache.observed_ms(release_id, position)
        assert measured is not None
        return measured

    assert 555_000 <= observed("A1") <= 570_000  # ~9:22
    assert 570_000 <= observed("A2") <= 590_000  # ~9:46
    assert 550_000 <= observed("B1") <= 570_000  # ~9:26
    assert cache.observed_ms(release_id, "A3") is None  # side-A closer
    assert cache.observed_ms(release_id, "B2") is None  # side-B closer


def test_a_track_played_many_times_keeps_only_recent_observations(
    tmp_path: Path,
) -> None:
    path = tmp_path / "durations.json"
    cache = DurationCache(path)
    for _ in range(50):
        cache.record(7, "A2", 180_000)

    stored = json.loads(path.read_text(encoding="utf-8"))

    assert len(stored["7"]["A2"]) == 9


def test_observations_that_age_out_stop_counting_toward_the_median(
    tmp_path: Path,
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    for _ in range(9):
        cache.record(7, "A2", 300_000)  # an old, wrong pressing

    for _ in range(9):
        cache.record(7, "A2", 180_000)  # the record actually on the shelf now

    assert cache.observed_ms(7, "A2") == 180_000


def test_an_oversized_cache_from_an_older_version_is_trimmed_on_load(
    tmp_path: Path,
) -> None:
    path = tmp_path / "durations.json"
    observations = [{"observed_ms": 180_000 + i, "at": ""} for i in range(40)]
    path.write_text(json.dumps({"7": {"A2": observations}}), encoding="utf-8")

    cache = DurationCache(path)

    assert cache.observed_ms(7, "A2") == 180_035  # median of the last nine


def unwritable(monkeypatch: pytest.MonkeyPatch) -> None:
    def _die(path: Path, payload: Any, **kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr("record_keeper.catalog.durations.write_json", _die)


def test_an_unwritable_cache_does_not_stop_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    unwritable(monkeypatch)

    cache.record(7, "A2", 180_000)

    assert cache.observed_ms(7, "A2") == 180_000  # still known for this session
