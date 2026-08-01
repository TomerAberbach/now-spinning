from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from record_keeper.catalog.collection import InMemoryCollection
from record_keeper.catalog.discogs import _primary_artist
from record_keeper.config import DiscogsConfig
from record_keeper.models import Identification, Release, Track


def _release() -> Release:
    tracks = (
        Track("A1", "A", 1, "Speak to Me", 67000),
        Track("A2", "A", 2, "Breathe (In the Air)", 163000),
        Track("A3", "A", 3, "On the Run", 216000),
        Track("B1", "B", 4, "Money", 382000),
    )
    return Release(
        discogs_id=123456,
        title="The Dark Side of the Moon",
        artist="Pink Floyd",
        tracks=tracks,
    )


def _collection() -> InMemoryCollection:
    other = Release(
        discogs_id=999,
        title="Abbey Road",
        artist="The Beatles",
        tracks=(Track("A1", "A", 1, "Come Together", 259000),),
    )
    return InMemoryCollection([_release(), other])


def _ident(artist: str, title: str) -> Identification:
    return Identification(
        title=title,
        artist=artist,
        album=None,
        acrid="x",
        duration_ms=None,
        play_offset_ms=0,
        score=90,
    )


def test_primary_artist_strips_discogs_disambiguation_suffix() -> None:
    release = SimpleNamespace(artists=[SimpleNamespace(name="Couch (15)")])

    assert _primary_artist(release) == "Couch"


def test_primary_artist_keeps_non_numeric_parentheticals() -> None:
    release = SimpleNamespace(artists=[SimpleNamespace(name="Sunny Day (Real Estate)")])

    assert _primary_artist(release) == "Sunny Day (Real Estate)"


def test_exact_match_resolves_track() -> None:
    match = _collection().match(_ident("Pink Floyd", "Money"), threshold=0.7)
    assert match is not None
    assert match.release.discogs_id == 123456
    assert match is not None
    assert match.track.position == "B1"
    assert match is not None
    assert match.score >= 0.7


def test_fuzzy_match_tolerates_minor_differences() -> None:
    match = _collection().match(_ident("Pink Floyd", "Breathe"), threshold=0.6)
    assert match is not None
    assert match.track.position == "A2"


def test_no_match_below_threshold_returns_none() -> None:
    match = _collection().match(
        _ident("Completely Different", "Unrelated Song"), threshold=0.7
    )
    assert match is None


def test_match_picks_correct_release_among_many() -> None:
    match = _collection().match(_ident("The Beatles", "Come Together"), threshold=0.7)
    assert match is not None
    assert match.release.discogs_id == 999


def test_featured_artist_list_still_matches_the_primary_credit() -> None:
    # ACR credits every featured artist; the Discogs release credits only
    # the primary. A real miss scored 0.67 against a 0.7 bar.
    match = _collection().match(
        _ident("Pink Floyd, Harrison Sands, Tyler Coolidge, Hooligan Lou", "Money"),
        threshold=0.7,
    )
    assert match is not None
    assert match.track.position == "B1"


def test_containment_requires_whole_words() -> None:
    # "Pink" inside another credit must not read as a full artist match
    # ("Pink Floydian Slip" is not Pink Floyd).
    match = _collection().match(
        _ident("Pink Floydian Slip Collective", "Unrelated Song"), threshold=0.7
    )
    assert match is None


def test_is_vinyl_accepts_lp_and_rejects_cd() -> None:
    from record_keeper.catalog.discogs import _is_vinyl

    lp = SimpleNamespace(formats=[{"name": "Vinyl", "descriptions": ["LP", "Album"]}])
    cd = SimpleNamespace(formats=[{"name": "CD", "descriptions": ["Album"]}])
    unknown = SimpleNamespace(formats=None)
    assert _is_vinyl(lp)
    assert not _is_vinyl(cd)
    assert not _is_vinyl(unknown)


def _submarine(durations: bool = False) -> InMemoryCollection:
    tracks = (
        Track(
            "A1", "A", 1, "Stuck On The Puzzle (Intro)", 55000 if durations else None
        ),
        Track("A2", "A", 2, "Hiding Tonight", 220000 if durations else None),
        Track("B5", "B", 5, "Stuck On The Puzzle", 201000 if durations else None),
        Track("B6", "B", 6, "Piledriver Waltz", 205000 if durations else None),
    )
    return InMemoryCollection(
        [
            Release(
                discogs_id=8750122,
                title="Submarine",
                artist="Alex Turner",
                tracks=tracks,
            )
        ]
    )


def _ident_with_duration(title: str, duration_ms: int | None) -> Identification:
    return Identification(
        title=title,
        artist="Alex Turner",
        album=None,
        acrid="x",
        duration_ms=duration_ms,
        play_offset_ms=0,
        score=49,
    )


def test_title_variant_resolved_by_acr_duration() -> None:
    # ACR matched the 53s intro recording but titles it without "(Intro)".
    match = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert match is not None
    assert match.track.position == "A1"
    # The full-length recording still resolves to the full track.
    match = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 201000), threshold=0.7
    )
    assert match is not None
    assert match.track.position == "B5"


def test_title_variant_tie_without_durations_prefers_earliest() -> None:
    # The real Submarine EP has no Discogs durations: the tie falls back to
    # tracklist order (intros precede their full siblings).
    match = _submarine().match(
        _ident_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert match is not None
    assert match.track.position == "A1"


def test_explicit_variant_title_beats_the_base_track() -> None:
    match = _submarine().match(
        _ident_with_duration("Stuck on the Puzzle (Intro)", 53000), threshold=0.7
    )
    assert match is not None
    assert match.track.position == "A1"
    match = _submarine().match(
        _ident_with_duration("Piledriver Waltz", None), threshold=0.7
    )
    assert match is not None
    assert match.track.position == "B6"


def test_tie_defers_to_the_current_tracking_context() -> None:
    # Confirming B5 mid-side: the title tie must not flip context to A1.
    match = _submarine().match(
        _ident_with_duration("Stuck On The Puzzle", 210000),
        threshold=0.7,
        prefer=(8750122, 5),
    )
    assert match is not None
    assert match.track.position == "B5"


def test_duration_evidence_beats_the_context_hint() -> None:
    # A 53s recording is the intro no matter where the playhead thinks it is.
    match = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 53000),
        threshold=0.7,
        prefer=(8750122, 5),
    )
    assert match is not None
    assert match.track.position == "A1"


def _ghibli():
    tracks = (
        Track("C3", "C", 8, "Howl’s Moving Castle", None),
        Track("D1", "D", 9, "Spirited Away", None),
        Track("D2", "D", 10, "My Neighbor Totoro", None),
    )
    return InMemoryCollection(
        [
            Release(
                discogs_id=35860810,
                title="A Symphonic Celebration",
                artist="Joe Hisaishi, Royal Philharmonic Orchestra",
                tracks=tracks,
            )
        ]
    )


def test_a_credited_source_work_matches_the_compilation_track() -> None:
    # ACR names the cue; the compilation lists the film it comes from.
    match = _ghibli().match(
        _ident(
            "Joe Hisaishi, Royal Philharmonic Orchestra",
            "One Summer's Day (The Name of Life) "
            "(Japanese Version / from 'Spirited Away')",
        ),
        threshold=0.7,
    )

    assert match is not None
    assert match.track.position == "D1"


def test_a_venue_qualifier_is_not_a_source_work() -> None:
    # "(Live from Wembley)" credits where the recording was made; only a
    # qualifier that is itself the credit names a work.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=1,
                title="Live",
                artist="A Band",
                tracks=(Track("A1", "A", 1, "Wembley", None),),
            )
        ]
    )

    match = collection.match(
        _ident("A Band", "Take Me Home (Live from Wembley)"), threshold=0.7
    )

    assert match is None


def _fake_discogs_release(release_id: int, title: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=release_id,
        title=title,
        artists=[SimpleNamespace(name="Artist")],
        tracklist=[],
        images=[],
        formats=[{"name": "Vinyl"}],
    )


def _fake_discogs_user(releases: list[Any]) -> SimpleNamespace:
    items = [SimpleNamespace(release=r) for r in releases]
    return SimpleNamespace(collection_folders=[SimpleNamespace(releases=items)])


def test_fetch_merges_multiple_collections_and_keeps_shared_releases_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from record_keeper.catalog.discogs import fetch_collection
    from record_keeper.config import DiscogsConfig

    shared = _fake_discogs_release(1, "Shared Album")
    users = {
        "tomer": _fake_discogs_user([shared, _fake_discogs_release(2, "Tomer Only")]),
        "partner": _fake_discogs_user(
            [shared, _fake_discogs_release(3, "Partner Only")]
        ),
    }
    fake_client = SimpleNamespace(user=users.__getitem__)

    def _client(user_agent: str, user_token: str) -> SimpleNamespace:
        return fake_client

    fake_module = SimpleNamespace(Client=_client)
    monkeypatch.setitem(sys.modules, "discogs_client", fake_module)

    releases = fetch_collection(DiscogsConfig(usernames=["tomer", "partner"]), "token")

    assert [r.discogs_id for r in releases] == [1, 2, 3]


def _fake_additions_client(
    monkeypatch: pytest.MonkeyPatch,
    listing: list[dict[str, Any]],
    releases: dict[int, Any],
) -> list[int]:
    """A client whose newest-additions page returns ``listing`` and whose
    release lookups resolve from ``releases``, counting the lookups."""
    import sys

    fetched: list[int] = []

    def _release(release_id: int) -> Any:
        fetched.append(release_id)
        return releases[release_id]

    def _get(url: str) -> dict[str, Any]:
        return {"releases": listing}

    fake_client = SimpleNamespace(
        _base_url="https://api.discogs.com",
        identity=lambda: SimpleNamespace(username="tomer"),
        _get=_get,
        release=_release,
    )

    def _client(user_agent: str, user_token: str) -> SimpleNamespace:
        return fake_client

    monkeypatch.setitem(sys.modules, "discogs_client", SimpleNamespace(Client=_client))
    return fetched


def _listed(release_id: int, *, format_name: str = "Vinyl") -> dict[str, Any]:
    return {"basic_information": {"id": release_id, "formats": [{"name": format_name}]}}


def test_additions_fetch_returns_only_releases_not_already_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from record_keeper.catalog.discogs import fetch_new_releases
    from record_keeper.config import DiscogsConfig

    bought_today = 2
    fetched = _fake_additions_client(
        monkeypatch,
        listing=[_listed(bought_today), _listed(1)],
        releases={bought_today: _fake_discogs_release(bought_today, "Bought Today")},
    )

    releases = fetch_new_releases(DiscogsConfig(), "token", known_ids={1})

    assert [r.discogs_id for r in releases] == [bought_today]
    assert fetched == [bought_today]


def test_additions_fetch_skips_a_newly_added_cd_without_fetching_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from record_keeper.catalog.discogs import fetch_new_releases
    from record_keeper.config import DiscogsConfig

    fetched = _fake_additions_client(
        monkeypatch, listing=[_listed(2, format_name="CD")], releases={}
    )

    releases = fetch_new_releases(DiscogsConfig(), "token", known_ids={1})

    assert releases == []
    assert fetched == []


def test_cache_is_ignored_when_the_configured_collections_change(
    tmp_path: Path,
) -> None:
    from record_keeper.catalog.discogs import load_cache, save_cache

    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=["tomer"])

    assert load_cache(path, ttl_hours=24.0, usernames=["tomer"]) is not None
    assert load_cache(path, ttl_hours=24.0, usernames=["tomer", "partner"]) is None


def _unreachable_discogs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stub the live fetch as unreachable; returns the list of attempts made."""
    import record_keeper.catalog.discogs as discogs

    attempts: list[str] = []

    def _fail(config: DiscogsConfig, token: str) -> list[Release]:
        attempts.append(token)
        raise ConnectionError("discogs is down")

    monkeypatch.setattr(discogs, "fetch_collection", _fail)
    return attempts


def test_expired_cache_is_used_when_discogs_cannot_be_reached(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from record_keeper.catalog.discogs import load_or_fetch_collection, save_cache
    from record_keeper.config import DiscogsConfig

    path = tmp_path / "cache.json"
    save_cache(path, [_release()], usernames=[])
    attempts = _unreachable_discogs(monkeypatch)

    collection = load_or_fetch_collection(
        DiscogsConfig(cache_path=path, cache_ttl_hours=0.0), "token"
    )

    assert attempts == ["token"]  # the cache really had expired
    assert [r.discogs_id for r in collection.releases] == [_release().discogs_id]


def test_unreachable_discogs_with_no_cache_at_all_still_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from record_keeper.catalog.discogs import load_or_fetch_collection
    from record_keeper.config import DiscogsConfig

    _unreachable_discogs(monkeypatch)

    with pytest.raises(ConnectionError):
        load_or_fetch_collection(
            DiscogsConfig(cache_path=tmp_path / "missing.json"), "token"
        )


def test_an_unwritable_cache_does_not_stop_a_fetched_collection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import record_keeper.catalog.discogs as discogs
    from record_keeper.catalog.discogs import load_or_fetch_collection
    from record_keeper.config import DiscogsConfig

    def _fetch(config: DiscogsConfig, token: str) -> list[Release]:
        return [_release()]

    monkeypatch.setattr(discogs, "fetch_collection", _fetch)

    def _die(path: Path, payload: Any, **kwargs: Any) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(discogs, "write_json", _die)

    collection = load_or_fetch_collection(
        DiscogsConfig(cache_path=tmp_path / "cache.json"), "token"
    )

    assert [r.discogs_id for r in collection.releases] == [_release().discogs_id]
