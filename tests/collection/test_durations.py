"""Observed track durations: cache, overlay, report, and session capture."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning.collection.cache import JsonReleaseStore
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
from now_spinning.replay import example, simulate
from tests.collection.test_live import FakeLibrary
from tests.paths import EXAMPLES

NOW = datetime(2026, 1, 1, tzinfo=UTC)

RELEASE = Release(
    discogs_id=7,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=None),
    ),
)


def test_observations_persist_and_median_wins(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    cache = DurationCache(path)
    cache.record(7, "A2", 180_000, at=NOW)
    cache.record(7, "A2", 300_000, at=NOW)  # a bad session
    cache.record(7, "A2", 182_000, at=NOW)

    reloaded = DurationCache(path)

    assert reloaded.observed_ms(7, "A2") == 182_000
    assert reloaded.observed_ms(7, "A1") is None


def test_overlay_fills_only_missing_durations(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(7, "A1", 500_000, at=NOW)  # disagrees with Discogs
    cache.record(7, "A2", 180_000, at=NOW)  # Discogs has none

    [overlaid] = cache.overlay([RELEASE])

    assert overlaid.tracks[0].duration_ms == 200_000  # Discogs stays authoritative
    assert overlaid.tracks[1].duration_ms == 180_000


def test_report_lists_missing_and_mismatched_only(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(7, "A1", 202_000, at=NOW)  # within tolerance: agreement
    cache.record(7, "A2", 180_000, at=NOW)  # missing on Discogs

    report = build_report(AsPublished([RELEASE]), cache)

    [(release, rows)] = report
    assert release.discogs_id == 7
    assert [(r.position, r.discogs_ms) for r in rows] == [("A2", None)]

    cache.record(7, "A1", 90_000, at=NOW)
    cache.record(7, "A1", 90_000, at=NOW)  # median now far off Discogs
    [(release, rows)] = build_report(AsPublished([RELEASE]), cache)
    assert [r.position for r in rows] == ["A1", "A2"]


def test_format_report_smoke(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    assert "agree" in format_report(build_report(AsPublished([RELEASE]), cache))

    cache.record(7, "A2", 181_000, at=NOW)
    text = format_report(build_report(AsPublished([RELEASE]), cache))
    assert "A2" in text and "3:01" in text and "missing" in text


def test_an_observation_is_stamped_with_the_moment_handed_in(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    DurationCache(path).record(7, "A2", 180_000, at=NOW)

    stored = json.loads(path.read_text(encoding="utf-8"))

    assert stored["7"]["A2"][0]["at"] == "2026-01-01T00:00:00+00:00"


def test_corrupt_cache_file_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "durations.json"
    path.write_text("not json")

    assert DurationCache(path).observed_ms(7, "A1") is None


async def test_kind_of_blue_session_yields_observed_durations(tmp_path: Path) -> None:
    # End-to-end: the recorded session must observe every gap/segue-bounded
    # track close to its true length, and skip the sides' last tracks,
    # whose run-out anchors under-measure deep fades.
    loaded = example.load(EXAMPLES / "kind-of-blue/data.jsonl")
    cache = DurationCache(tmp_path / "durations.json")

    await simulate(loaded, durations=cache)

    release_id = loaded.release.discogs_id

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
        cache.record(7, "A2", 180_000, at=NOW)

    stored = json.loads(path.read_text(encoding="utf-8"))

    assert len(stored["7"]["A2"]) == 9


def test_observations_that_age_out_stop_counting_toward_the_median(
    tmp_path: Path,
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    for _ in range(9):
        cache.record(7, "A2", 300_000, at=NOW)  # an old, wrong pressing

    for _ in range(9):
        cache.record(7, "A2", 180_000, at=NOW)  # the record actually on the shelf now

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

    monkeypatch.setattr("now_spinning.collection.durations.write_json", _die)


def test_an_unwritable_cache_does_not_stop_the_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    unwritable(monkeypatch)

    cache.record(7, "A2", 180_000, at=NOW)

    assert cache.observed_ms(7, "A2") == 180_000  # still known for this session


# -- the collection read through what sessions measured -------------------------


BLANK = Release(
    discogs_id=9,
    title="Blank",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=None),),
)
# Something for a fetch to find, so that a pass moves the generation without
# touching the release the overlay is being watched on.
OTHER = Release(
    discogs_id=10,
    title="Other",
    artist="Artist",
    tracks=(Track(position="A1", title="Two", duration_ms=200_000),),
)

QUERY = Query(artist="Artist", title="One", duration_ms=190_000)


def timed(cache: DurationCache, *releases: Release) -> LiveCollection:
    return LiveCollection(
        releases,
        source=None,
        store=None,
        durations=cache,
        config=DiscogsConfig(),
        wall_clock=lambda: NOW,
    )


def test_a_blank_duration_is_filled_from_what_was_observed(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(BLANK.discogs_id, "A1", 190_000, at=NOW)

    collection = timed(cache, BLANK)

    assert collection.releases[0].tracks[0].duration_ms == 190_000


def test_matching_runs_against_the_filled_durations(tmp_path: Path) -> None:
    # Two tracks the query scores identically; the tie breaks on how close
    # each duration sits to the identified recording's length. Against blanks there is
    # nothing to break the tie with and the first wins, so this only passes
    # if the overlay reached the releases the match was made over.
    two_takes = Release(
        discogs_id=11,
        title="Takes",
        artist="Artist",
        tracks=(
            Track(position="A1", title="One", duration_ms=400_000),
            Track(position="A2", title="One", duration_ms=None),
        ),
    )
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(two_takes.discogs_id, "A2", 190_000, at=NOW)

    matches = timed(cache, two_takes).match(QUERY, threshold=0.7)

    assert matches
    assert matches[0].track.position == "A2"


async def test_an_observation_reaches_the_tracklist_only_once_the_collection_swaps(
    tmp_path: Path,
) -> None:
    # Never mid-side: a duration measured under the record now playing would
    # otherwise arm the timing model beneath it.
    config = DiscogsConfig(cache_path=tmp_path / "cache.json")
    cache = DurationCache(tmp_path / "durations.json")
    collection = LiveCollection(
        [BLANK],
        source=FakeLibrary(additions=[OTHER]),
        store=None,
        durations=cache,
        config=config,
        wall_clock=lambda: NOW,
    )

    cache.record(BLANK.discogs_id, "A1", 190_000, at=NOW)

    assert collection.releases[0].tracks[0].duration_ms is None

    await collection.fetch_additions()

    assert collection.releases[0].tracks[0].duration_ms == 190_000


async def test_an_observed_duration_is_written_off_the_loop(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    collection = timed(cache, BLANK)

    async with collection:
        collection.observe_duration(BLANK.discogs_id, "A1", 190_000)
        # The write is fire-and-forget: a track boundary does not stop for an
        # fsync, so nothing has reached the cache yet.
        assert cache.observed_ms(BLANK.discogs_id, "A1") is None

    assert cache.observed_ms(BLANK.discogs_id, "A1") == 190_000


async def test_a_fetch_does_not_write_observed_durations_to_the_collection_cache(
    tmp_path: Path,
) -> None:
    # The fetch sits beneath the overlay, so what it caches is the raw
    # Discogs view. A measured duration written there would come back on the
    # next startup looking like one Discogs published, and the report whose
    # job is spotting that disagreement would call it agreement.
    config = DiscogsConfig(cache_path=tmp_path / "cache.json")
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(BLANK.discogs_id, "A1", 190_000, at=NOW)
    collection = LiveCollection(
        [],
        source=FakeLibrary(additions=[BLANK]),
        store=JsonReleaseStore(config.cache_path, config.usernames),
        durations=cache,
        config=config,
        wall_clock=lambda: NOW,
    )

    await collection.fetch_additions()

    assert collection.releases[0].tracks[0].duration_ms == 190_000
    assert '"duration_ms": null' in config.cache_path.read_text(encoding="utf-8")
