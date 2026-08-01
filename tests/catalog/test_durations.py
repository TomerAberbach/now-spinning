"""Observed track durations: cache, overlay, report, and session capture."""

import json
from pathlib import Path
from typing import Any

import pytest

from record_keeper.catalog.collection import InMemoryCollection
from record_keeper.catalog.durations import (
    DurationCache,
    TimedCollection,
    build_report,
    format_report,
)
from record_keeper.catalog.refresh import RefreshingCollection
from record_keeper.catalog.release import Release, Track
from record_keeper.config import DiscogsConfig
from record_keeper.identify.identification import Identification
from record_keeper.journal import fixture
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


# -- the collection read through what sessions measured -------------------------


BLANK = Release(
    discogs_id=9,
    title="Blank",
    artist="Artist",
    tracks=(Track(position="A1", side="A", index=1, title="One", duration_ms=None),),
)

QUERY = Identification(
    title="One",
    artist="Artist",
    album="Blank",
    fingerprint_id="x",
    duration_ms=190_000,
    play_offset_ms=0,
    score=90,
)


def timed(cache: DurationCache, *releases: Release) -> TimedCollection:
    return TimedCollection(InMemoryCollection(releases), cache)


def test_a_blank_duration_is_filled_from_what_was_observed(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(BLANK.discogs_id, "A1", 190_000)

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
            Track(position="A1", side="A", index=1, title="One", duration_ms=400_000),
            Track(position="A2", side="A", index=2, title="One", duration_ms=None),
        ),
    )
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(two_takes.discogs_id, "A2", 190_000)

    match = timed(cache, two_takes).match(QUERY, threshold=0.7)

    assert match is not None
    assert match.track.position == "A2"


def test_an_observation_reaches_the_tracklist_only_once_the_collection_swaps(
    tmp_path: Path,
) -> None:
    # Never mid-side: a duration measured under the record now playing would
    # otherwise arm the timing model beneath it.
    cache = DurationCache(tmp_path / "durations.json")
    inner = _SwappableCollection(BLANK)
    collection = TimedCollection(inner, cache)

    cache.record(BLANK.discogs_id, "A1", 190_000)

    assert collection.releases[0].tracks[0].duration_ms is None

    inner.swap()

    assert collection.releases[0].tracks[0].duration_ms == 190_000


class _SwappableCollection(InMemoryCollection):
    """A collection whose generation moves on demand."""

    def __init__(self, *releases: Release):
        super().__init__(releases)
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def swap(self) -> None:
        self._generation += 1


async def test_an_observed_duration_is_written_off_the_loop(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    collection = timed(cache, BLANK)

    async with collection:
        collection.observe_duration(BLANK.discogs_id, "A1", 190_000)
        # The write is fire-and-forget: a track boundary does not stop for an
        # fsync, so nothing has reached the cache yet.
        assert cache.observed_ms(BLANK.discogs_id, "A1") is None

    assert cache.observed_ms(BLANK.discogs_id, "A1") == 190_000


async def test_a_refresh_does_not_write_observed_durations_to_the_collection_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The refresh sits beneath the overlay, so what it caches is the raw
    # Discogs view. A measured duration written there would come back on the
    # next startup looking like one Discogs published, and the report whose
    # job is spotting that disagreement would call it agreement.
    import record_keeper.catalog.refresh as refresh

    def _fetch_new(*_: object) -> list[Release]:
        return [BLANK]

    monkeypatch.setattr(refresh, "fetch_new_releases", _fetch_new)
    config = DiscogsConfig(cache_path=tmp_path / "cache.json")
    cache = DurationCache(tmp_path / "durations.json")
    cache.record(BLANK.discogs_id, "A1", 190_000)
    refreshing = RefreshingCollection(InMemoryCollection([]), config, "token")
    collection = TimedCollection(refreshing, cache)

    await refreshing.refresh_additions()

    assert collection.releases[0].tracks[0].duration_ms == 190_000
    assert '"duration_ms": null' in config.cache_path.read_text(encoding="utf-8")
