import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning import example
from now_spinning.collection.cache import JsonReleaseCache
from now_spinning.collection.collection import Query
from now_spinning.collection.durations import (
    DurationCache,
    build_report,
    format_report,
)
from now_spinning.collection.live import LiveCollection
from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import AsPublished
from now_spinning.config import DiscogsConfig
from now_spinning.example.replay import simulate
from tests.collection.fakes import FakeReleaseSource
from tests.paths import EXAMPLES

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_observations_persist_and_median_wins(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    duration_cache = DurationCache(path)
    duration_cache.record(7, "A2", 180_000)
    duration_cache.record(7, "A2", 300_000)
    duration_cache.record(7, "A2", 182_000)

    reloaded_duration_cache = DurationCache(path)

    assert reloaded_duration_cache.observed_ms(7, "A2") == 182_000
    assert reloaded_duration_cache.observed_ms(7, "A1") is None


def test_overlay_fills_a_missing_duration(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    duration_cache.record(7, "A2", 180_000)

    [overlaid_release] = duration_cache.overlay([RELEASE])

    assert overlaid_release.tracks[1].duration_ms == 180_000


@pytest.mark.parametrize(
    ("observations", "overlaid_ms"),
    [
        ([205_000, 205_000, 205_000], 200_000),
        ([140_000, 140_000, 140_000], 140_000),
        ([140_000, 140_000], 200_000),
    ],
    ids=["agreeing", "contradicting", "too few to contradict"],
)
def test_overlay_replaces_a_published_duration_only_observations_contradict(
    tmp_path: Path, observations: list[int], overlaid_ms: int
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    for observed_ms in observations:
        duration_cache.record(7, "A1", observed_ms)

    [overlaid_release] = duration_cache.overlay([RELEASE])

    assert overlaid_release.tracks[0].duration_ms == overlaid_ms


def test_report_lists_missing_and_mismatched_only(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    duration_cache.record(7, "A1", 202_000)
    duration_cache.record(7, "A2", 180_000)

    report = build_report(AsPublished([RELEASE]), duration_cache)

    [(release, rows)] = report
    assert release.discogs_id == 7
    assert [(row.position, row.discogs_ms) for row in rows] == [("A2", None)]

    duration_cache.record(7, "A1", 90_000)
    duration_cache.record(7, "A1", 90_000)
    [(release, rows)] = build_report(AsPublished([RELEASE]), duration_cache)
    assert [row.position for row in rows] == ["A1", "A2"]


def test_format_report_smoke(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    assert "agree" in format_report(
        build_report(AsPublished([RELEASE]), duration_cache)
    )

    duration_cache.record(7, "A2", 181_000)
    text = format_report(build_report(AsPublished([RELEASE]), duration_cache))
    assert "A2" in text and "3:01" in text and "missing" in text


RELEASE = Release(
    discogs_id=7,
    title="AlbumSession",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=None),
    ),
)


def test_a_cache_written_with_a_moment_per_observation_still_reads(
    tmp_path: Path,
) -> None:
    path = tmp_path / "durations.json"
    path.write_text(
        json.dumps(
            {"7": {"A2": [{"observed_ms": 180_000, "at": "2026-01-01T00:00:00+00:00"}]}}
        )
    )

    assert DurationCache(path).observed_ms(7, "A2") == 180_000


def test_corrupt_cache_file_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    path.write_text("not json")

    assert DurationCache(path).observed_ms(7, "A1") is None


async def test_kind_of_blue_session_yields_observed_durations(tmp_path: Path) -> None:
    loaded = example.load(EXAMPLES / "kind-of-blue/data.jsonl")
    duration_cache = DurationCache(tmp_path / "durations.json")

    await simulate(loaded, duration_cache=duration_cache)

    release_id = loaded.release.discogs_id

    def observed(position: str) -> int:
        measured = duration_cache.observed_ms(release_id, position)
        assert measured is not None
        return measured

    assert 555_000 <= observed("A1") <= 570_000
    assert 570_000 <= observed("A2") <= 590_000
    assert 550_000 <= observed("B1") <= 570_000
    assert duration_cache.observed_ms(release_id, "A3") is None
    assert duration_cache.observed_ms(release_id, "B2") is None


def test_a_track_played_many_times_keeps_only_recent_observations(
    tmp_path: Path,
) -> None:
    path = tmp_path / "durations.json"
    duration_cache = DurationCache(path)
    for _ in range(50):
        duration_cache.record(7, "A2", 180_000)

    stored = json.loads(path.read_text(encoding="utf-8"))

    assert len(stored["7"]["A2"]) == 9


def test_observations_that_age_out_stop_counting_toward_the_median(
    tmp_path: Path,
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    for _ in range(9):
        duration_cache.record(7, "A2", 300_000)

    for _ in range(9):
        duration_cache.record(7, "A2", 180_000)

    assert duration_cache.observed_ms(7, "A2") == 180_000


def test_an_oversized_cache_from_an_older_version_is_trimmed_on_load(
    tmp_path: Path,
) -> None:
    path = tmp_path / "durations.json"
    observations = [{"observed_ms": 180_000 + i, "at": ""} for i in range(40)]
    path.write_text(json.dumps({"7": {"A2": observations}}), encoding="utf-8")

    duration_cache = DurationCache(path)

    assert duration_cache.observed_ms(7, "A2") == 180_035


def test_an_unwritable_cache_does_not_stop_the_session(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "missing" / "durations.json")

    duration_cache.record(7, "A2", 180_000)

    assert duration_cache.observed_ms(7, "A2") == 180_000


def test_a_blank_duration_is_filled_from_what_was_observed(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    duration_cache.record(BLANK.discogs_id, "A1", 190_000)

    collection = collection_timed_by(duration_cache, BLANK)

    assert collection.releases[0].tracks[0].duration_ms == 190_000


def test_matching_runs_against_the_filled_durations(tmp_path: Path) -> None:
    two_takes_release = Release(
        discogs_id=11,
        title="Takes",
        artist="Artist",
        tracks=(
            Track(position="A1", title="One", duration_ms=400_000),
            Track(position="A2", title="One", duration_ms=None),
        ),
    )
    duration_cache = DurationCache(tmp_path / "durations.json")
    duration_cache.record(two_takes_release.discogs_id, "A2", 190_000)

    # Both tracks match the title, so only the filled duration can pick A2.
    readings = collection_timed_by(duration_cache, two_takes_release).find(
        QUERY, threshold=0.7
    )

    assert readings
    assert readings[0].track.position == "A2"


BLANK = Release(
    discogs_id=9,
    title="Blank",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=None),),
)
OTHER = Release(
    discogs_id=10,
    title="Other",
    artist="Artist",
    tracks=(Track(position="A1", title="Two", duration_ms=200_000),),
)

QUERY = Query(artist="Artist", title="One", duration_ms=190_000)


async def test_an_observation_reaches_the_tracklist_only_once_the_collection_swaps(
    tmp_path: Path,
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    collection = LiveCollection(
        [BLANK],
        source=FakeReleaseSource(additions=[OTHER]),
        release_cache=None,
        duration_cache=duration_cache,
        config=DiscogsConfig(),
    )

    duration_cache.record(BLANK.discogs_id, "A1", 190_000)

    assert collection.releases[0].tracks[0].duration_ms is None

    await collection.fetch_additions()

    assert collection.releases[0].tracks[0].duration_ms == 190_000


async def test_an_observed_duration_is_written_off_the_loop(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    collection = collection_timed_by(duration_cache, BLANK)

    async with collection:
        collection.observe_duration(BLANK.discogs_id, "A1", 190_000)
        assert duration_cache.observed_ms(BLANK.discogs_id, "A1") is None

    assert duration_cache.observed_ms(BLANK.discogs_id, "A1") == 190_000


def collection_timed_by(
    duration_cache: DurationCache, *releases: Release
) -> LiveCollection:
    return LiveCollection(
        releases,
        source=None,
        release_cache=None,
        duration_cache=duration_cache,
        config=DiscogsConfig(),
    )


async def test_a_fetch_does_not_write_observed_durations_to_the_collection_cache(
    tmp_path: Path,
) -> None:
    config = DiscogsConfig()
    release_cache_path = tmp_path / "discogs.json"
    duration_cache = DurationCache(tmp_path / "durations.json")
    duration_cache.record(BLANK.discogs_id, "A1", 190_000)
    collection = LiveCollection(
        [],
        source=FakeReleaseSource(additions=[BLANK]),
        release_cache=JsonReleaseCache(release_cache_path, config.usernames),
        duration_cache=duration_cache,
        config=config,
    )

    await collection.fetch_additions()

    assert collection.releases[0].tracks[0].duration_ms == 190_000
    assert '"duration_ms": null' in release_cache_path.read_text(encoding="utf-8")


def test_a_median_being_read_is_unmoved_by_an_observation_recorded_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The identify thread reads the median while a worker records, and the
    list it is reading is never edited under it."""
    duration_cache = DurationCache(tmp_path / "durations.json")
    for _ in range(9):
        duration_cache.record(7, "A2", 300_000)
    seen: list[int] = []

    def _median_while_recording(observed: Any) -> int:
        for observed_ms in observed:
            if not seen:
                duration_cache.record(7, "A2", 180_000)
            seen.append(observed_ms)
        return seen[len(seen) // 2]

    monkeypatch.setattr(
        "now_spinning.collection.durations.median", _median_while_recording
    )

    assert duration_cache.observed_ms(7, "A2") == 300_000
    assert seen == [300_000] * 9
