from pathlib import Path

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.durations import DurationCache, duration_cache_path
from now_spinning.collection.reader import CollectionRead, CollectionReader
from now_spinning.collection.release import Release, Track
from tests.collection.fakes import fetched


def test_the_collection_is_read_with_the_observed_durations_laid_over(
    tmp_path: Path,
) -> None:
    keep(tmp_path, a_release(1, duration_ms=None))
    DurationCache(duration_cache_path(tmp_path)).record(1, "A1", 200_000)

    read = CollectionReader(tmp_path, works=False).read()

    assert [track.duration_ms for track in read.releases[0].tracks] == [200_000]
    assert read.fetched_at is not None


def test_a_collection_fetched_since_is_read_again(tmp_path: Path) -> None:
    keep(tmp_path, a_release(1))
    reader = CollectionReader(tmp_path, works=False)
    reader.read()

    keep(tmp_path, a_release(1), a_release(2))

    assert [release.discogs_id for release in reader.read().releases] == [1, 2]


def test_a_duration_observed_since_is_read_again(tmp_path: Path) -> None:
    keep(tmp_path, a_release(1, duration_ms=None))
    reader = CollectionReader(tmp_path, works=False)
    reader.read()

    DurationCache(duration_cache_path(tmp_path)).record(1, "A1", 200_000)

    assert reader.read().releases[0].tracks[0].duration_ms == 200_000


def test_an_unchanged_collection_is_parsed_once(tmp_path: Path) -> None:
    keep(tmp_path, a_release(1))
    reader = CollectionReader(tmp_path, works=False)

    assert reader.read() is reader.read()


def test_there_is_no_collection_before_the_first_fetch(tmp_path: Path) -> None:
    assert CollectionReader(tmp_path, works=True).read() == CollectionRead()


def test_a_cache_of_another_shape_is_no_collection(tmp_path: Path) -> None:
    release_cache_path(tmp_path).write_text('{"releases": [{}]}', encoding="utf-8")

    assert CollectionReader(tmp_path, works=True).read() == CollectionRead()


def test_another_collection_cache_is_read_with_durations_from_the_cache_directory(
    tmp_path: Path,
) -> None:
    install = tmp_path / "install"
    copied = tmp_path / "copied"
    keep(install, a_release(1))
    keep(copied, a_release(2, duration_ms=None))
    DurationCache(duration_cache_path(install)).record(2, "A1", 200_000)

    read = CollectionReader(
        install, works=False, releases_path=release_cache_path(copied)
    ).read()

    assert [release.discogs_id for release in read.releases] == [2]
    assert read.releases[0].tracks[0].duration_ms == 200_000


def keep(cache_dir: Path, *releases: Release) -> None:
    JsonReleaseCache(release_cache_path(cache_dir), []).save(fetched(*releases))


def a_release(discogs_id: int, *, duration_ms: int | None = 100_000) -> Release:
    return Release(
        discogs_id=discogs_id,
        title="Kind of Blue",
        artist="Miles Davis",
        tracks=(Track("A1", "So What", duration_ms),),
    )
