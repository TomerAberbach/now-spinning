from record_keeper.catalog.discogs import Collection
from record_keeper.models import Identification, Release, Track


def _release():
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


def _collection():
    other = Release(
        discogs_id=999,
        title="Abbey Road",
        artist="The Beatles",
        tracks=(Track("A1", "A", 1, "Come Together", 259000),),
    )
    return Collection([_release(), other])


def _ident(artist, title):
    return Identification(
        title=title,
        artist=artist,
        album=None,
        acrid="x",
        duration_ms=None,
        play_offset_ms=0,
        score=90,
    )


def test_exact_match_resolves_track():
    match = _collection().match(_ident("Pink Floyd", "Money"), threshold=0.7)
    assert match is not None
    assert match.release.discogs_id == 123456
    assert match.track.position == "B1"
    assert match.score >= 0.7


def test_fuzzy_match_tolerates_minor_differences():
    match = _collection().match(_ident("Pink Floyd", "Breathe"), threshold=0.6)
    assert match is not None
    assert match.track.position == "A2"


def test_no_match_below_threshold_returns_none():
    match = _collection().match(
        _ident("Completely Different", "Unrelated Song"), threshold=0.7
    )
    assert match is None


def test_match_picks_correct_release_among_many():
    match = _collection().match(_ident("The Beatles", "Come Together"), threshold=0.7)
    assert match is not None
    assert match.release.discogs_id == 999
