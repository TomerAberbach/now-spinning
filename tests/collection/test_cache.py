import json
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import now_spinning.collection.cache as cache_module
from now_spinning.collection.cache import (
    JsonReleaseCache,
    ReleaseCache,
    load_or_fetch_collection,
    read_cache,
)
from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import AsPublished
from now_spinning.journal.reader import of_kind
from tests.collection.fakes import FakeReleaseSource


def _release() -> Release:
    tracks = (
        Track("A1", "Speak to Me", 67000),
        Track("A2", "Breathe (In the Air)", 163000),
        Track("A3", "On the Run", 216000),
        Track("B1", "Money", 382000),
    )
    return Release(
        discogs_id=123456,
        title="The Dark Side of the Moon",
        artist="Pink Floyd",
        tracks=tracks,
    )


def release_cache_at(
    path: Path, usernames: list[str] | None = None
) -> JsonReleaseCache:
    return JsonReleaseCache(path, usernames or [])


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    release_cache_at(path, ["tomer"]).save(AsPublished([_release()]))

    assert release_cache_at(path, ["tomer"]).load(ttl_hours=24.0) is not None
    assert release_cache_at(path, ["tomer", "partner"]).load(ttl_hours=24.0) is None


def test_a_cached_release_comes_back_filed_as_it_was(tmp_path: Path) -> None:
    release_cache = release_cache_at(tmp_path / "cache.json")
    filed_release = replace(_release(), genres=("Rock",), styles=("Prog Rock",))
    release_cache.save(AsPublished([filed_release]))

    assert release_cache.load(ttl_hours=24.0) == (filed_release,)


def test_a_cache_written_before_records_were_filed_still_loads(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    release_cache = release_cache_at(path)
    release_cache.save(AsPublished([_release()]))
    payload = json.loads(path.read_text(encoding="utf-8"))
    for cached_release in payload["releases"]:
        del cached_release["genres"], cached_release["styles"]
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert release_cache.load(ttl_hours=24.0) == (_release(),)


def test_a_missing_or_unreadable_file_is_no_cache(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    release_cache = release_cache_at(path)

    assert release_cache.load(ttl_hours=24.0) is None

    path.write_text("{not json", encoding="utf-8")

    assert release_cache.load(ttl_hours=24.0) is None


def test_the_whole_cache_is_read_back_whatever_its_age(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    release_cache_at(path, ["tomer"]).save(AsPublished([_release()]))

    assert read_cache(path) == [_release()]


def test_a_file_that_is_not_a_cache_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    path.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="not a collection cache"):
        read_cache(path)


def test_a_store_loads_what_it_saved(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", ["tomer"])
    release_cache.save(AsPublished([_release()]))

    assert release_cache.load(ttl_hours=24.0) == (_release(),)
    assert release_cache.load(ttl_hours=0.0) is None


async def test_a_fresh_store_saves_the_startup_a_fetch(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_cache.save(AsPublished([_release()]))
    release_source = FakeReleaseSource(all_releases=ConnectionError("never asked"))

    published = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=24.0
    )

    assert [release.discogs_id for release in published] == [_release().discogs_id]


async def test_a_fetch_is_kept_for_the_next_startup(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    assert release_cache.load(ttl_hours=24.0) == (_release(),)


class ThreadRecordingCache(ReleaseCache):
    def __init__(self) -> None:
        self.saved_on: list[threading.Thread] = []

    def load(self, ttl_hours: float) -> AsPublished | None:
        return None

    def save(self, published: AsPublished) -> None:
        self.saved_on.append(threading.current_thread())


async def test_a_fetch_is_saved_off_the_loop(tmp_path: Path) -> None:
    release_cache = ThreadRecordingCache()
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    assert release_cache.saved_on != [threading.current_thread()]
    assert len(release_cache.saved_on) == 1


async def test_expired_cache_is_used_when_discogs_cannot_be_reached(
    tmp_path: Path,
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_cache.save(AsPublished([_release()]))
    release_source = FakeReleaseSource(all_releases=ConnectionError("discogs is down"))

    published = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=0.0
    )

    assert [release.discogs_id for release in published] == [_release().discogs_id]


async def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    tmp_path: Path,
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "missing.json", [])
    release_source = FakeReleaseSource(all_releases=ConnectionError("discogs is down"))

    with pytest.raises(ConnectionError):
        await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)


async def test_an_unwritable_cache_does_not_stop_a_fetched_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def _die(path: Path, payload: Any, **kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(cache_module, "write_json", _die)
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    published = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=24.0
    )

    assert [release.discogs_id for release in published] == [_release().discogs_id]


async def test_loading_the_collection_is_journaled_however_it_was_loaded(
    tmp_path: Path, journal_file: Path
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)
    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    loaded = of_kind(journal_file, "collection.loaded")
    assert [entry["releases"] for entry in loaded] == [1, 1]
