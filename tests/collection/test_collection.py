from record_keeper.collection.collection import InMemoryCollection
from record_keeper.collection.release import Release, Track, TrackRef
from record_keeper.identify.identification import Identification


def _release() -> Release:
    tracks = (
        Track("A1", 1, "Speak to Me", 67000),
        Track("A2", 2, "Breathe (In the Air)", 163000),
        Track("A3", 3, "On the Run", 216000),
        Track("B1", 4, "Money", 382000),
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
        tracks=(Track("A1", 1, "Come Together", 259000),),
    )
    return InMemoryCollection([_release(), other])


def _ident(artist: str, title: str) -> Identification:
    return Identification(
        title=title,
        artist=artist,
        album=None,
        fingerprint_id="x",
        duration_ms=None,
        play_offset_ms=0,
        confidence=90,
    )


def test_exact_match_resolves_track() -> None:
    match = _collection().match(_ident("Pink Floyd", "Money"), threshold=0.7)
    assert match is not None
    assert match.release.discogs_id == 123456
    assert match is not None
    assert match.track.position == "B1"
    assert match is not None
    assert match.similarity >= 0.7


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
    # An identification credits every featured artist; the Discogs release credits only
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


def _at(collection: InMemoryCollection, position: str) -> TrackRef:
    """Where the playhead would be, sitting on ``position``."""
    release = collection.releases[0]
    track = next(t for t in release.tracks if t.position == position)
    return release.ref(track)


def _submarine(durations: bool = False) -> InMemoryCollection:
    tracks = (
        Track("A1", 1, "Stuck On The Puzzle (Intro)", 55000 if durations else None),
        Track("A2", 2, "Hiding Tonight", 220000 if durations else None),
        Track("B5", 5, "Stuck On The Puzzle", 201000 if durations else None),
        Track("B6", 6, "Piledriver Waltz", 205000 if durations else None),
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
        fingerprint_id="x",
        duration_ms=duration_ms,
        play_offset_ms=0,
        confidence=49,
    )


def test_title_variant_resolved_by_identified_duration() -> None:
    # The 53s intro recording matched but is titled without "(Intro)".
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
    collection = _submarine()
    match = collection.match(
        _ident_with_duration("Stuck On The Puzzle", 210000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert match is not None
    assert match.track.position == "B5"


def test_duration_evidence_beats_the_context_hint() -> None:
    # A 53s recording is the intro no matter where the playhead thinks it is.
    collection = _submarine(durations=True)
    match = collection.match(
        _ident_with_duration("Stuck on the puzzle", 53000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert match is not None
    assert match.track.position == "A1"


def _ghibli():
    tracks = (
        Track("C3", 8, "Howl’s Moving Castle", None),
        Track("D1", 9, "Spirited Away", None),
        Track("D2", 10, "My Neighbor Totoro", None),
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
    # The identification names the cue; the compilation lists the film it comes from.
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
                tracks=(Track("A1", 1, "Wembley", None),),
            )
        ]
    )

    match = collection.match(
        _ident("A Band", "Take Me Home (Live from Wembley)"), threshold=0.7
    )

    assert match is None
