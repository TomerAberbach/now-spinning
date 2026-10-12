import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from now_spinning import journal
from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.covers import CoverCache
from now_spinning.collection.release import Release
from now_spinning.collection.source import CoverSource, FoundCover
from now_spinning.journal.reader import read

RELEASE = Release(discogs_id=11, title="Spirit of Eden", artist="Talk Talk")
OTHER_RELEASE = Release(discogs_id=12, title="Laughing Stock", artist="Talk Talk")
FRONT = b"\xff\xd8 a front cover"
TTL = timedelta(days=30)
NOW = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)


class FakeCoverSource(CoverSource):
    def __init__(self, found: FoundCover | None):
        self._found = found
        self.asked: list[int] = []

    async def front_cover(self, release: Release) -> FoundCover | None:
        self.asked.append(release.discogs_id)
        # A request takes turns of the loop, which another fetch may take.
        await asyncio.sleep(0)
        return self._found


async def test_a_found_cover_is_kept_on_disk(tmp_path: Path) -> None:
    covers = _covers(tmp_path, FakeCoverSource(FoundCover(FRONT, via="master")))

    await covers.fetch(RELEASE.discogs_id)

    kept = covers.kept(RELEASE.discogs_id)
    assert kept is not None and kept.read_bytes() == FRONT


@pytest.mark.parametrize(
    "found,already_kept,expected",
    [
        (FoundCover(FRONT, via="master"), False, True),
        (FoundCover(FRONT, via="master"), True, False),
        (None, False, False),
    ],
    ids=["found", "kept before", "none filed"],
)
async def test_a_fetch_says_whether_it_kept_a_cover(
    found: FoundCover | None, already_kept: bool, expected: bool, tmp_path: Path
) -> None:
    covers = _covers(tmp_path, FakeCoverSource(found))
    if already_kept:
        await covers.fetch(RELEASE.discogs_id)

    kept = await covers.fetch(RELEASE.discogs_id)

    assert kept is expected


async def test_a_kept_cover_is_not_looked_up_again(tmp_path: Path) -> None:
    source = FakeCoverSource(FoundCover(FRONT, via="master"))
    covers = _covers(tmp_path, source)

    await covers.fetch(RELEASE.discogs_id)
    await _covers(tmp_path, source).fetch(RELEASE.discogs_id)

    assert source.asked == [RELEASE.discogs_id]


async def test_a_release_with_no_cover_is_looked_up_again_only_after_the_ttl(
    tmp_path: Path,
) -> None:
    source = FakeCoverSource(None)
    await _covers(tmp_path, source, now=NOW).fetch(RELEASE.discogs_id)

    await _covers(tmp_path, source, now=NOW + TTL - timedelta(seconds=1)).fetch(
        RELEASE.discogs_id
    )
    await _covers(tmp_path, source, now=NOW + TTL).fetch(RELEASE.discogs_id)

    assert source.asked == [RELEASE.discogs_id, RELEASE.discogs_id]
    assert _covers(tmp_path, source).kept(RELEASE.discogs_id) is None


async def test_fetches_made_together_look_a_release_up_once(tmp_path: Path) -> None:
    source = FakeCoverSource(None)
    covers = _covers(tmp_path, source)

    await asyncio.gather(
        covers.fetch(RELEASE.discogs_id),
        covers.fetch(RELEASE.discogs_id),
        covers.fetch(OTHER_RELEASE.discogs_id),
    )

    assert sorted(source.asked) == [RELEASE.discogs_id, OTHER_RELEASE.discogs_id]
    assert source.asked.count(RELEASE.discogs_id) == 1
    assert await covers_looked_up_again(tmp_path, source) == []


async def covers_looked_up_again(directory: Path, source: FakeCoverSource) -> list[int]:
    """Which releases a later fetch of both asks about again, inside the ttl."""
    source.asked.clear()
    covers = _covers(directory, source)
    await covers.fetch(RELEASE.discogs_id)
    await covers.fetch(OTHER_RELEASE.discogs_id)
    return source.asked


async def test_a_release_outside_the_collection_is_not_looked_up(
    tmp_path: Path,
) -> None:
    source = FakeCoverSource(FoundCover(FRONT, via="release"))

    await _covers(tmp_path, source).fetch(999)

    assert source.asked == []


async def test_the_journal_says_how_each_cover_was_found(
    tmp_path: Path, journal_file: Path
) -> None:
    found_source = FakeCoverSource(FoundCover(FRONT, via="search"))
    missing_source = FakeCoverSource(None)

    await _covers(tmp_path, found_source).fetch(RELEASE.discogs_id)
    await _covers(tmp_path, missing_source).fetch(OTHER_RELEASE.discogs_id)

    assert [
        (entry["kind"], entry["release_id"], entry.get("via"))
        for entry in _journaled(journal_file)
        if entry["kind"].startswith("cover.")
    ] == [("cover.found", 11, "search"), ("cover.missing", 12, None)]


def _covers(directory: Path, source: CoverSource, *, now: datetime = NOW) -> CoverCache:
    return CoverCache(
        directory,
        InMemoryCollection([RELEASE, OTHER_RELEASE]),
        source,
        ttl=TTL,
        wall_clock=lambda: now,
    )


def _journaled(path: Path) -> list[dict[str, Any]]:
    journal.close()
    return list(read(path))
