import json
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from now_spinning.clock import utc_now
from now_spinning.collection.cache import (
    Fetched,
    JsonReleaseCache,
    load_or_fetch_collection,
    read_fetched,
)
from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import AsPublished
from now_spinning.journal.reader import of_kind
from tests.collection.fakes import FakeReleaseSource, fetched


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    release_cache_at(path, ["tomer"]).save(fetched(_release()))

    assert loaded(release_cache_at(path, ["tomer"]), ttl_hours=24.0) is not None
    assert loaded(release_cache_at(path, ["tomer", "partner"]), ttl_hours=24.0) is None


def test_a_cached_release_comes_back_filed_as_it_was(tmp_path: Path) -> None:
    release_cache = release_cache_at(tmp_path / "cache.json")
    filed_release = replace(_release(), genres=("Rock",), styles=("Prog Rock",))
    release_cache.save(fetched(filed_release))

    assert loaded(release_cache, ttl_hours=24.0) == (filed_release,)


def test_a_cache_written_before_genres_and_styles_were_kept_still_loads(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache.json"
    release_cache = release_cache_at(path)
    release_cache.save(fetched(_release()))
    payload = json.loads(path.read_text(encoding="utf-8"))
    for cached_release in payload["releases"]:
        del cached_release["genres"], cached_release["styles"]
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert loaded(release_cache, ttl_hours=24.0) == (_release(),)


def test_a_missing_or_unreadable_file_is_no_cache(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    release_cache = release_cache_at(path)

    assert loaded(release_cache, ttl_hours=24.0) is None

    path.write_text("{not json", encoding="utf-8")

    assert loaded(release_cache, ttl_hours=24.0) is None


def test_the_whole_cache_is_read_back_whatever_its_age(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    release_cache_at(path, ["tomer"]).save(fetched(_release()))

    assert read_fetched(path).published == (_release(),)


def release_cache_at(
    path: Path, usernames: list[str] | None = None
) -> JsonReleaseCache:
    return JsonReleaseCache(path, usernames or [])


def loaded(release_cache: JsonReleaseCache, *, ttl_hours: float) -> AsPublished | None:
    loaded = release_cache.load(ttl_hours)
    return None if loaded is None else loaded.published


def test_a_file_that_is_not_a_cache_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "cache.json"
    path.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="not a collection cache"):
        read_fetched(path)


def test_a_cache_loads_what_it_saved(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", ["tomer"])
    release_cache.save(fetched(_release()))

    assert loaded(release_cache, ttl_hours=24.0) == (_release(),)
    assert loaded(release_cache, ttl_hours=0.0) is None


async def test_a_fresh_cache_saves_the_startup_a_fetch(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_cache.save(fetched(_release()))
    release_source = FakeReleaseSource(all_releases=ConnectionError("never asked"))

    loaded = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=24.0
    )

    assert [release.discogs_id for release in loaded.published] == [
        _release().discogs_id
    ]


async def test_a_fetch_is_kept_for_the_next_startup(tmp_path: Path) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    assert loaded(release_cache, ttl_hours=24.0) == (_release(),)


async def test_a_fetch_is_saved_off_the_loop(tmp_path: Path) -> None:
    release_cache = ThreadRecordingCache(tmp_path / "cache.json")
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    assert release_cache.saved_on != [threading.current_thread()]
    assert len(release_cache.saved_on) == 1


class ThreadRecordingCache(JsonReleaseCache):
    def __init__(self, path: Path) -> None:
        super().__init__(path, [])
        self.saved_on: list[threading.Thread] = []

    def load(self, ttl_hours: float) -> Fetched | None:
        return None

    def save(self, fetched: Fetched) -> None:
        self.saved_on.append(threading.current_thread())


async def test_expired_cache_is_used_when_discogs_cannot_be_reached(
    tmp_path: Path,
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_cache.save(fetched(_release()))
    release_source = FakeReleaseSource(all_releases=ConnectionError("discogs is down"))

    loaded = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=0.0
    )

    assert [release.discogs_id for release in loaded.published] == [
        _release().discogs_id
    ]


async def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    tmp_path: Path,
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "missing.json", [])
    release_source = FakeReleaseSource(all_releases=ConnectionError("discogs is down"))

    with pytest.raises(ConnectionError):
        await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)


async def test_an_unwritable_cache_does_not_stop_a_fetched_collection(
    tmp_path: Path,
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "missing" / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    loaded = await load_or_fetch_collection(
        release_source, release_cache, ttl_hours=24.0
    )

    assert [release.discogs_id for release in loaded.published] == [
        _release().discogs_id
    ]


async def test_a_fetch_the_cache_could_not_keep_is_as_old_as_the_fetch(
    tmp_path: Path,
) -> None:
    path = tmp_path / "cache" / "cache.json"
    release_cache = JsonReleaseCache(path, [])
    release_cache.save(fetched(_release()))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["fetched_at"] -= 48 * 3600.0
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.parent.chmod(0o555)
    try:
        loaded = await load_or_fetch_collection(
            FakeReleaseSource(all_releases=[_release()]),
            release_cache,
            ttl_hours=24.0,
        )
    finally:
        path.parent.chmod(0o755)

    assert loaded.age_s(utc_now()) == pytest.approx(0.0, abs=60.0)
    assert release_cache.load(float("inf")) is not None


async def test_loading_the_collection_is_journaled_however_it_was_loaded(
    tmp_path: Path, journal_file: Path
) -> None:
    release_cache = JsonReleaseCache(tmp_path / "cache.json", [])
    release_source = FakeReleaseSource(all_releases=[_release()])

    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)
    await load_or_fetch_collection(release_source, release_cache, ttl_hours=24.0)

    loaded = of_kind(journal_file, "collection.loaded")
    assert [entry["releases"] for entry in loaded] == [1, 1]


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
