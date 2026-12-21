import asyncio
import json
import math
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.clock import utc_now
from now_spinning.collection.cache import JsonReleaseCache
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.live import LiveCollection
from now_spinning.collection.release import Release, Track
from now_spinning.collection.source import WorkSearch
from now_spinning.collection.work import Work, WorkFacts, WorkName
from now_spinning.collection.works import WorkCache, WorkLearning
from now_spinning.config import DiscogsConfig, WrongSecret
from now_spinning.journal.reader import of_kind
from now_spinning.progress import unreported
from tests.collection.fakes import FakeReleaseSource, fetched
from tests.collection.test_works import FakeWorkSource
from tests.fakes import Clock


class DiscogsConfigAt(DiscogsConfig):
    """A Discogs config with the directory its caches are kept in, which the
    process passes beside the config and a test needs in one hand."""

    cache_dir: Path


NOW = datetime(2026, 1, 1, tzinfo=UTC)

OWNED = Release(
    discogs_id=1,
    title="Owned",
    artist="Artist",
    tracks=(Track(position="A1", title="One", duration_ms=200_000),),
)
BOUGHT_LATER = Release(
    discogs_id=2,
    title="Bought Later",
    artist="Artist",
    tracks=(Track(position="A1", title="Two", duration_ms=None),),
)


@pytest.fixture
def config(tmp_path: Path) -> DiscogsConfigAt:
    return DiscogsConfigAt(cache_dir=tmp_path)


async def test_fetch_picks_up_a_release_added_after_startup(
    config: DiscogsConfigAt,
) -> None:
    collection = collection_fetching(config, [OWNED, BOUGHT_LATER])

    await collection.fetch_full()

    assert [release.discogs_id for release in collection.releases] == [1, 2]


async def test_failed_fetch_keeps_the_collection_it_already_had(
    config: DiscogsConfigAt,
) -> None:
    collection = collection_fetching(config, ConnectionError("discogs is down"))

    error = await collection.fetch_full()

    assert error == "ConnectionError"
    assert [release.discogs_id for release in collection.releases] == [1]


async def test_fetch_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfigAt,
) -> None:
    collection = collection_fetching(config, [OWNED, BOUGHT_LATER])

    await collection.fetch_full()

    assert "Bought Later" in (config.cache_dir / "discogs.json").read_text(
        encoding="utf-8"
    )


async def test_an_additions_fetch_appends_a_release_bought_since_startup(
    config: DiscogsConfigAt,
) -> None:
    collection, asked_about = collection_finding_additions(config, [BOUGHT_LATER])

    await collection.fetch_additions()

    assert [release.discogs_id for release in collection.releases] == [1, 2]
    assert asked_about == [{OWNED.discogs_id}]


async def test_an_additions_fetch_leaves_the_collection_alone_when_nothing_is_new(
    config: DiscogsConfigAt,
) -> None:
    collection, _ = collection_finding_additions(config, [])

    await collection.fetch_additions()

    assert [release.discogs_id for release in collection.releases] == [1]


async def test_a_failed_additions_fetch_keeps_the_collection_it_already_had(
    config: DiscogsConfigAt,
) -> None:
    collection, _ = collection_finding_additions(
        config, ConnectionError("discogs is down")
    )

    await collection.fetch_additions()

    assert [release.discogs_id for release in collection.releases] == [1]


async def test_an_additions_fetch_rewrites_the_cache_for_the_next_startup(
    config: DiscogsConfigAt,
) -> None:
    collection, _ = collection_finding_additions(config, [BOUGHT_LATER])

    await collection.fetch_additions()

    assert "Bought Later" in (config.cache_dir / "discogs.json").read_text(
        encoding="utf-8"
    )


async def test_an_additions_fetch_leaves_the_cache_as_old_as_the_full_fetch(
    config: DiscogsConfigAt,
) -> None:
    release_cache = JsonReleaseCache(config.cache_dir / "discogs.json", [])
    collection = LiveCollection(
        fetched(OWNED, age_s=20 * 3600.0),
        source=FakeReleaseSource(additions=[BOUGHT_LATER]),
        release_cache=release_cache,
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
    )

    await collection.fetch_additions()

    kept = release_cache.load(ttl_hours=24.0)
    assert kept is not None
    assert kept.age_s(utc_now()) == pytest.approx(20 * 3600.0, abs=60.0)


@pytest.mark.parametrize("fetched_at", [{}, {"fetched_at": None}])
async def test_an_additions_fetch_leaves_a_cache_of_unknown_age_expired(
    config: DiscogsConfigAt, fetched_at: dict[str, None]
) -> None:
    path = config.cache_dir / "discogs.json"
    cached_releases: list[object] = []
    path.write_text(
        json.dumps(
            {"version": 4, "usernames": [], "releases": cached_releases, **fetched_at}
        ),
        encoding="utf-8",
    )
    release_cache = JsonReleaseCache(path, [])
    stale = release_cache.load(ttl_hours=math.inf)
    assert stale is not None
    collection = LiveCollection(
        stale,
        source=FakeReleaseSource(additions=[BOUGHT_LATER]),
        release_cache=release_cache,
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
    )

    await collection.fetch_additions()

    assert release_cache.load(ttl_hours=24.0) is None


@pytest.mark.parametrize(
    ("fetch_method", "additions"),
    [("fetch_full", [OWNED, BOUGHT_LATER]), ("fetch_additions", [BOUGHT_LATER])],
)
async def test_a_swapped_collection_announces_a_new_generation(
    config: DiscogsConfigAt,
    fetch_method: str,
    additions: list[Release],
) -> None:
    collection = collection_over(
        config, FakeReleaseSource(all_releases=additions, additions=additions)
    )
    before = collection.generation

    await getattr(collection, fetch_method)()

    assert collection.generation != before


def test_a_request_is_refused_while_nothing_is_fetching(
    config: DiscogsConfigAt,
) -> None:
    config.min_additions_interval_s = 0.0
    collection, _ = collection_finding_additions(config, [])

    assert collection.request_additions() is None


async def test_a_wait_past_a_generation_ends_when_a_fetch_adds_a_release(
    config: DiscogsConfigAt,
) -> None:
    collection, _ = collection_finding_additions(config, [BOUGHT_LATER])
    generation = collection.generation
    waiting = asyncio.create_task(collection.wait_past(generation))
    await asyncio.sleep(0)

    await collection.fetch_additions()

    assert await asyncio.wait_for(waiting, 1.0) == collection.generation != generation


async def test_a_request_while_a_fetch_is_queued_waits_for_that_fetch(
    config: DiscogsConfigAt,
) -> None:
    config.min_additions_interval_s = 3600.0
    collection, _ = collection_finding_additions(config, [])

    async with collection:
        first = collection.request_additions()
        second = collection.request_additions()

    assert first is not None
    assert second == first


@pytest.mark.parametrize(("waited_s", "allowed"), [(3599.0, False), (3600.0, True)])
async def test_a_request_is_allowed_an_interval_after_the_last_fetch(
    config: DiscogsConfigAt, waited_s: float, allowed: bool
) -> None:
    config.min_additions_interval_s = 3600.0
    clock = Clock(1000.0)
    release_source = FakeReleaseSource(additions=[])
    collection = collection_over(config, release_source, clock=clock)

    async with collection:
        collection.request_additions()
        await _until_asked(release_source, times=1)
        clock.advance(waited_s)
        request = collection.request_additions()

    assert (request is not None) is allowed


async def test_a_refused_request_is_journaled_with_when_the_next_is_allowed(
    config: DiscogsConfigAt, journal_file: Path
) -> None:
    config.min_additions_interval_s = 3600.0
    clock = Clock(1000.0)
    release_source = FakeReleaseSource(additions=[])
    collection = collection_over(config, release_source, clock=clock)

    async with collection:
        collection.request_additions()
        await _until_asked(release_source, times=1)
        clock.advance(600.0)
        collection.request_additions()

    journal.close()
    [refused] = of_kind(journal_file, "collection.additions_refused")
    assert refused["allowed_in_s"] == 3000.0


async def test_a_request_is_journaled_with_how_long_ago_the_collection_fetched(
    config: DiscogsConfigAt, journal_file: Path
) -> None:
    collection = collection_over(
        config, FakeReleaseSource(additions=[]), fetched_age_s=FOUR_HOURS_S
    )

    async with collection:
        collection.request_additions()

    journal.close()
    [requested] = of_kind(journal_file, "collection.additions_requested")
    assert requested["fetched_s_ago"] == pytest.approx(FOUR_HOURS_S, abs=60.0)


async def test_an_additions_fetch_is_as_recent_a_fetch_as_a_full_one(
    config: DiscogsConfigAt, journal_file: Path
) -> None:
    config.cache_ttl_hours = 24.0
    config.min_additions_interval_s = 3600.0
    release_source = FakeReleaseSource(additions=[])
    collection = collection_over(config, release_source, fetched_age_s=FOUR_HOURS_S)

    async with collection:
        collection.request_additions()
        await _until_asked(release_source, times=1)
        collection.request_additions()

    journal.close()
    [refused] = of_kind(journal_file, "collection.additions_refused")
    assert refused["fetched_s_ago"] == pytest.approx(0.0, abs=60.0)


FOUR_HOURS_S = 4 * 3600.0


async def test_a_request_is_allowed_soon_after_an_additions_fetch_failed(
    config: DiscogsConfigAt,
) -> None:
    config.min_additions_interval_s = 3600.0
    clock = Clock(1000.0)
    release_source = FakeReleaseSource(additions=ConnectionError("discogs is down"))
    collection = collection_over(config, release_source, clock=clock)

    async with collection:
        collection.request_additions()
        await _until_asked(release_source, times=1)
        clock.advance(120.0)
        request = collection.request_additions()

    assert request is not None


async def test_a_request_is_allowed_soon_after_the_full_fetch_in_its_place_failed(
    config: DiscogsConfigAt,
) -> None:
    config.min_additions_interval_s = 3600.0
    clock = Clock(1000.0)
    release_source = FakeReleaseSource(all_releases=ConnectionError("discogs is down"))
    collection = collection_over(config, release_source, clock=clock)

    async with collection:
        collection.request_additions()
        await collection.fetch_again(unreported)
        clock.advance(120.0)
        request = collection.request_additions()

    assert request is not None


async def _until_asked(release_source: FakeReleaseSource, *, times: int) -> None:
    async with asyncio.timeout(1.0):
        while len(release_source.asked_about) < times:
            await asyncio.sleep(0)


def collection_finding_additions(
    config: DiscogsConfigAt, additions: list[Release] | Exception
) -> tuple[LiveCollection, list[set[int]]]:
    release_source = FakeReleaseSource(additions=additions)
    return collection_over(config, release_source), release_source.asked_about


def test_a_failed_fetch_retries_well_inside_the_ttl(config: DiscogsConfigAt) -> None:
    config.cache_ttl_hours = 24.0
    collection = collection_fetching(config, ConnectionError("discogs is down"))

    assert collection.next_full_delay(succeeded=True) == 24 * 3600.0
    assert collection.next_full_delay(succeeded=False) <= 3600.0


def test_a_ttl_shorter_than_the_retry_is_not_made_less_frequent(
    config: DiscogsConfigAt,
) -> None:
    config.cache_ttl_hours = 0.05
    collection = collection_fetching(config, [])

    assert collection.next_full_delay(succeeded=False) == pytest.approx(180.0)


def test_the_first_full_fetch_falls_due_on_the_ttl_from_the_cached_fetch(
    config: DiscogsConfigAt,
) -> None:
    config.cache_ttl_hours = 24.0
    collection = LiveCollection(
        fetched(OWNED, age_s=20 * 3600.0),
        source=FakeReleaseSource(all_releases=[]),
        release_cache=JsonReleaseCache(config.cache_dir / "discogs.json", []),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
    )

    assert collection.first_full_delay() == pytest.approx(4 * 3600.0, abs=60.0)


def test_a_cache_past_the_ttl_is_fetched_at_once(config: DiscogsConfigAt) -> None:
    config.cache_ttl_hours = 24.0
    collection = LiveCollection(
        fetched(OWNED, age_s=30 * 3600.0),
        source=FakeReleaseSource(all_releases=[]),
        release_cache=JsonReleaseCache(config.cache_dir / "discogs.json", []),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
    )

    assert collection.first_full_delay() == 0.0


def test_a_fresh_fetch_waits_the_whole_ttl(config: DiscogsConfigAt) -> None:
    config.cache_ttl_hours = 24.0
    collection = collection_fetching(config, [])

    assert collection.first_full_delay() == pytest.approx(24 * 3600.0, abs=60.0)


def collection_fetching(
    config: DiscogsConfigAt, releases: list[Release] | Exception
) -> LiveCollection:
    return collection_over(config, FakeReleaseSource(all_releases=releases))


def collection_over(
    config: DiscogsConfigAt,
    release_source: FakeReleaseSource,
    *,
    clock: Callable[[], float] = time.monotonic,
    fetched_age_s: float = 0.0,
) -> LiveCollection:
    return LiveCollection(
        fetched(OWNED, age_s=fetched_age_s),
        source=release_source,
        release_cache=JsonReleaseCache(
            config.cache_dir / "discogs.json", config.usernames
        ),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
        clock=clock,
    )


async def test_the_works_are_learned_at_start_and_after_each_fetch(
    config: DiscogsConfigAt,
) -> None:
    lookup = FakeWorkSource({}, {})
    learning = WorkLearning(
        WorkCache(config.cache_dir / "works.json"),
        lookup,
        ttl=timedelta(days=30),
        wall_clock=lambda: NOW,
    )
    collection = LiveCollection(
        fetched(OWNED),
        source=FakeReleaseSource(all_releases=[OWNED, BOUGHT_LATER]),
        release_cache=JsonReleaseCache(
            config.cache_dir / "discogs.json", config.usernames
        ),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
        works=learning,
    )

    async with collection:
        await asyncio.sleep(0)
        assert lookup.asked == ["One"]
        await collection.fetch_full()
        async with asyncio.timeout(5):
            while len(lookup.asked) < 2:
                await asyncio.sleep(0.01)

    assert lookup.asked == ["One", "Two"]


async def test_what_was_learned_is_laid_over_the_tracklist_when_the_pass_ends(
    config: DiscogsConfigAt,
) -> None:
    facts = WorkFacts(unambiguous=True, names=(WorkName("Uno", unambiguous=True),))
    uno = Work(("One", "Uno"), ("Artist",))
    lookup = FakeWorkSource(
        {"One": WorkSearch((uno,), True), "Uno": WorkSearch((uno,), True)}, {}
    )
    learning = WorkLearning(
        WorkCache(config.cache_dir / "works.json"),
        lookup,
        ttl=timedelta(days=30),
        wall_clock=lambda: NOW,
    )
    collection = LiveCollection(
        fetched(OWNED),
        source=FakeReleaseSource(all_releases=[OWNED]),
        release_cache=JsonReleaseCache(
            config.cache_dir / "discogs.json", config.usernames
        ),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
        works=learning,
    )

    async with collection:
        generation = collection.generation
        async with asyncio.timeout(5):
            while collection.generation == generation:
                await asyncio.sleep(0.01)

    assert collection.generation == generation + 1
    assert collection.releases[0].tracks[0].work == facts


async def test_fetching_again_swaps_the_collection_and_reports_its_releases(
    config: DiscogsConfigAt,
) -> None:
    reported: list[tuple[int, int | None]] = []

    async with collection_fetching(config, [OWNED, BOUGHT_LATER]) as collection:
        error = await collection.fetch_again(
            lambda done, total: reported.append((done, total))
        )

        assert error is None
        assert len(collection.releases) == 2
        assert reported == [(2, None)]


async def test_fetching_again_answers_why_it_failed_and_keeps_the_collection(
    config: DiscogsConfigAt,
) -> None:
    async with collection_fetching(config, OSError("unreachable")) as collection:
        error = await collection.fetch_again(lambda _done, _total: None)

        assert error == "OSError"
        assert len(collection.releases) == 1


async def test_fetching_again_with_a_refused_token_answers_what_to_fix(
    config: DiscogsConfigAt,
) -> None:
    refusal = WrongSecret("set DISCOGS_TOKEN")
    async with collection_fetching(config, refusal) as collection:
        error = await collection.fetch_again(lambda _done, _total: None)

        assert error == "set DISCOGS_TOKEN"


async def test_learning_again_asks_about_a_title_learned_already(
    config: DiscogsConfigAt,
) -> None:
    lookup = FakeWorkSource({}, {})
    cache = WorkCache(config.cache_dir / "works.json")
    cache.record("Artist", "One", None, at=NOW - timedelta(days=1))
    collection = LiveCollection(
        fetched(OWNED),
        source=FakeReleaseSource(),
        release_cache=JsonReleaseCache(
            config.cache_dir / "discogs.json", config.usernames
        ),
        duration_cache=DurationCache(config.cache_dir / "durations.json"),
        config=config,
        works=WorkLearning(
            cache, lookup, ttl=timedelta(days=30), wall_clock=lambda: NOW
        ),
    )
    reported: list[tuple[int, int | None]] = []

    async with collection:
        error = await collection.learn_again(
            lambda done, total: reported.append((done, total))
        )

    assert error is None
    assert lookup.asked == ["One"]
    assert reported == [(1, 1)]
