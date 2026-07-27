"""Keeping the in-memory collection current without restarting."""

import pytest

import record_keeper.catalog.refresh as refresh
from record_keeper.catalog.discogs import Collection
from record_keeper.catalog.durations import DurationCache
from record_keeper.catalog.refresh import CollectionRefresher
from record_keeper.config import DiscogsConfig
from record_keeper.models import Release, Track

OWNED = Release(
    discogs_id=1,
    title="Owned",
    artist="Artist",
    tracks=(Track(position="A1", side="A", index=1, title="One", duration_ms=200_000),),
)
BOUGHT_LATER = Release(
    discogs_id=2,
    title="Bought Later",
    artist="Artist",
    tracks=(Track(position="A1", side="A", index=1, title="Two", duration_ms=None),),
)


@pytest.fixture
def config(tmp_path):
    return DiscogsConfig(cache_path=tmp_path / "cache.json")


def refresher_fetching(monkeypatch, config, releases, durations=None):
    """A refresher over a one-release collection, whose fetch returns
    ``releases`` (or raises, if ``releases`` is an exception)."""

    def _fetch(_config, _token):
        if isinstance(releases, Exception):
            raise releases
        return releases

    monkeypatch.setattr(refresh, "fetch_collection", _fetch)
    collection = Collection([OWNED])
    return CollectionRefresher(collection, config, "token", durations), collection


def test_refresh_picks_up_a_release_added_after_startup(monkeypatch, config):
    refresher, collection = refresher_fetching(
        monkeypatch, config, [OWNED, BOUGHT_LATER]
    )

    refresher.refresh_once()

    assert [r.discogs_id for r in collection.releases] == [1, 2]


def test_failed_refresh_keeps_the_collection_it_already_had(monkeypatch, config):
    refresher, collection = refresher_fetching(
        monkeypatch, config, ConnectionError("discogs is down")
    )

    refreshed = refresher.refresh_once()

    assert not refreshed
    assert [r.discogs_id for r in collection.releases] == [1]


def test_refresh_applies_durations_observed_during_this_run(
    monkeypatch, config, tmp_path
):
    durations = DurationCache(tmp_path / "durations.json")
    durations.record(BOUGHT_LATER.discogs_id, "A1", 190_000)
    refresher, collection = refresher_fetching(
        monkeypatch, config, [BOUGHT_LATER], durations
    )

    refresher.refresh_once()

    assert collection.releases[0].tracks[0].duration_ms == 190_000


def test_refresh_rewrites_the_cache_for_the_next_startup(monkeypatch, config):
    refresher, _ = refresher_fetching(monkeypatch, config, [OWNED, BOUGHT_LATER])

    refresher.refresh_once()

    assert "Bought Later" in config.cache_path.read_text(encoding="utf-8")
