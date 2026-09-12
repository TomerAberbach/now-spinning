import pytest

from now_spinning.collection.collection import InMemoryCollection, Query
from now_spinning.collection.release import Release, Track, TrackRef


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


def _collection() -> InMemoryCollection:
    other = Release(
        discogs_id=999,
        title="Abbey Road",
        artist="The Beatles",
        tracks=(Track("A1", "Come Together", 259000),),
    )
    return InMemoryCollection([_release(), other])


def _ident(artist: str, title: str) -> Query:
    return Query(artist=artist, title=title)


def test_exact_match_resolves_track() -> None:
    matches = _collection().match(_ident("Pink Floyd", "Money"), threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 123456
    assert matches
    assert matches[0].track.position == "B1"
    assert matches
    assert matches[0].similarity >= 0.7


def test_fuzzy_match_tolerates_minor_differences() -> None:
    matches = _collection().match(_ident("Pink Floyd", "Breathe"), threshold=0.6)
    assert matches
    assert matches[0].track.position == "A2"


def test_no_match_below_threshold_returns_none() -> None:
    matches = _collection().match(
        _ident("Completely Different", "Unrelated Song"), threshold=0.7
    )
    assert not matches


def test_match_picks_correct_release_among_many() -> None:
    matches = _collection().match(_ident("The Beatles", "Come Together"), threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 999


def test_featured_artist_list_still_matches_the_primary_credit() -> None:
    matches = _collection().match(
        _ident("Pink Floyd, Harrison Sands, Tyler Coolidge, Hooligan Lou", "Money"),
        threshold=0.7,
    )
    assert matches
    assert matches[0].track.position == "B1"


def test_containment_requires_whole_words() -> None:
    matches = _collection().match(
        _ident("Pink Floydian Slip Collective", "Unrelated Song"), threshold=0.7
    )
    assert not matches


def _at(collection: InMemoryCollection, position: str) -> TrackRef:
    release = collection.releases[0]
    track = next(t for t in release.tracks if t.position == position)
    return release.ref(track)


def _submarine(durations: bool = False) -> InMemoryCollection:
    tracks = (
        Track("A1", "Stuck On The Puzzle (Intro)", 55000 if durations else None),
        Track("A2", "Hiding Tonight", 220000 if durations else None),
        Track("B5", "Stuck On The Puzzle", 201000 if durations else None),
        Track("B6", "Piledriver Waltz", 205000 if durations else None),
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


def _ident_with_duration(title: str, duration_ms: int | None) -> Query:
    return Query(artist="Alex Turner", title=title, duration_ms=duration_ms)


def test_title_variant_resolved_by_identified_duration() -> None:
    matches = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "A1"
    matches = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 201000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "B5"


def test_title_variant_tie_without_durations_prefers_earliest() -> None:
    matches = _submarine().match(
        _ident_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "A1"


def test_explicit_variant_title_beats_the_base_track() -> None:
    matches = _submarine().match(
        _ident_with_duration("Stuck on the Puzzle (Intro)", 53000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "A1"
    matches = _submarine().match(
        _ident_with_duration("Piledriver Waltz", None), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "B6"


def test_tie_defers_to_the_current_tracking_context() -> None:
    collection = _submarine()
    matches = collection.match(
        _ident_with_duration("Stuck On The Puzzle", 210000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert matches
    assert matches[0].track.position == "B5"


def test_duration_evidence_beats_the_context_hint() -> None:
    collection = _submarine(durations=True)
    matches = collection.match(
        _ident_with_duration("Stuck on the puzzle", 53000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert matches
    assert matches[0].track.position == "A1"


@pytest.mark.parametrize(
    "tracks,query,position",
    [
        pytest.param(
            (
                Track("C3", "Howl’s Moving Castle", None),
                Track("D1", "Spirited Away", None),
                Track("D2", "My Neighbor Totoro", None),
            ),
            "One Summer's Day (The Name of Life) "
            "(Japanese Version / from 'Spirited Away')",
            "D1",
            id="parenthesized",
        ),
        pytest.param(
            (
                Track("A1", "Nausicaä Of The Valley Of The Wind", None),
                Track("A2", "Kiki’s Delivery Service", None),
            ),
            "The Legend of the Wind - from 'Nausicaä of the Valley of the Wind'",
            "A1",
            id="after-a-dash",
        ),
    ],
)
def test_a_credited_source_work_matches_the_compilation_track(
    tracks: tuple[Track, ...], query: str, position: str
) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=35860810,
                title="A Symphonic Celebration",
                artist="Joe Hisaishi, Royal Philharmonic Orchestra",
                tracks=tracks,
            )
        ]
    )

    matches = collection.match(
        _ident("Joe Hisaishi, Royal Philharmonic Orchestra", query), threshold=0.7
    )

    assert matches
    assert matches[0].track.position == position


@pytest.mark.parametrize(
    "query",
    [
        "Take Me Home - Live from Wembley",
        "Take Me Home (Live from Wembley)",
    ],
    ids=["after-a-dash", "parenthesized"],
)
def test_a_venue_qualifier_is_not_a_source_work(query: str) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=1,
                title="Live",
                artist="A Band",
                tracks=(Track("A1", "Wembley", None),),
            )
        ]
    )

    matches = collection.match(_ident("A Band", query), threshold=0.7)

    assert not matches


def _la_la_land() -> InMemoryCollection:
    tracks = (
        Track("A1", "Another Day Of Sun", None),
        Track("A2", "Someone In The Crowd", None),
        Track("A6", "City Of Stars", None),
    )
    return InMemoryCollection(
        [
            Release(
                discogs_id=9713132,
                title="La La Land (Original Motion Picture Soundtrack)",
                artist="Justin Hurwitz",
                tracks=tracks,
            )
        ]
    )


def test_the_performers_credit_still_matches_the_composers_release() -> None:
    matches = _la_la_land().match(
        _ident(
            "Emma Stone, Callie Hernandez, Sonoya Mizuno, Jessica Rothe",
            "Someone In The Crowd",
        ),
        threshold=0.7,
    )

    assert matches
    assert matches[0].track.position == "A2"


def test_an_exact_artist_does_not_carry_a_title_naming_no_track() -> None:
    matches = _la_la_land().match(_ident("Justin Hurwitz", "Credits"), threshold=0.7)

    assert not matches


def test_artist_agreement_separates_releases_sharing_a_title() -> None:
    covered = Release(
        discogs_id=2,
        title="Covers",
        artist="A Tribute Band",
        tracks=(Track("A1", "Money", None),),
    )
    collection = InMemoryCollection([covered, _release()])

    matches = collection.match(_ident("Pink Floyd", "Money"), threshold=0.7)

    assert matches
    assert matches[0].release.discogs_id == 123456


def test_a_title_ties_its_own_spelling_without_parentheses() -> None:
    night_train = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B3", "I Got It Bad (And That Ain't Good)", None),),
    )
    ellington = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("C4", "I Got It Bad And That Ain't Good", None),),
    )
    collection = InMemoryCollection([ellington, night_train])

    plain = _ident("The Oscar Peterson Trio", "I Got It Bad And That Ain't Good")
    matches = collection.match(plain, threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 5179490
    assert matches[0].similarity == 1.0

    parenthesized = _ident("Duke Ellington", "I Got It Bad (And That Ain't Good)")
    matches = collection.match(parenthesized, threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 2226368
    assert matches[0].similarity == 1.0


def test_a_medley_matches_when_either_side_names_one_part() -> None:
    medley = InMemoryCollection(
        [
            Release(
                discogs_id=9713132,
                title="La La Land (Original Motion Picture Soundtrack)",
                artist="Justin Hurwitz",
                tracks=(
                    Track("B4", "Engagement Party", None),
                    Track("B6", "Epilogue / The End", None),
                ),
            )
        ]
    )

    matches = medley.match(_ident("Justin Hurwitz", "Epilogue"), threshold=0.7)
    assert matches
    assert matches[0].track.position == "B6"

    matches = medley.match(
        _ident("Justin Hurwitz", "It's Over / Engagement Party"), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "B4"


def test_a_slash_inside_a_word_does_not_split_a_title() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=5,
                title="Singles",
                artist="A Band",
                tracks=(Track("A1", "9/11", None),),
            )
        ]
    )

    assert collection.match(_ident("A Band", "11"), threshold=0.7) == ()


@pytest.mark.parametrize(
    "credited,listed,query_artist,query_title",
    [
        pytest.param(
            "Justin Hurwitz",
            "Herman's Habit",
            "Justin Hurwitz",
            "Herman’s Habit",
            id="in-the-title",
        ),
        pytest.param(
            "Sinead O'Connor",
            "Troy",
            "Sinead O’Connor",
            "Troy",
            id="in-the-artist",
        ),
    ],
)
def test_a_typographic_apostrophe_matches_an_ascii_one(
    credited: str, listed: str, query_artist: str, query_title: str
) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=6,
                title="Soundtrack",
                artist=credited,
                tracks=(Track("A5", listed, None),),
            )
        ]
    )

    matches = collection.match(_ident(query_artist, query_title), 0.8)

    assert matches
    assert matches[0].similarity == 1.0


@pytest.mark.parametrize(
    "query,listed",
    [
        ("The Faster the Treadmill (EP Version)", "The Faster The Treadmill..."),
        ("The Faster the Treadmill - EP Version", "The Faster The Treadmill..."),
        ("The Faster the Treadmill", "The Faster The Treadmill... - EP Version"),
    ],
    ids=[
        "parenthesized-on-the-query",
        "dashed-on-the-query",
        "dashed-on-the-track",
    ],
)
def test_a_qualifier_is_dropped_on_either_side(query: str, listed: str) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=17542006,
                title="Cool Is Just A Number",
                artist="I Fight Dragons",
                tracks=(Track("A3", listed, None),),
            )
        ]
    )

    matches = collection.match(_ident("I Fight Dragons", query), 0.8)

    assert matches
    assert matches[0].track.position == "A3"


def _owned_twice() -> InMemoryCollection:
    ep = Release(
        discogs_id=17542006,
        title="Cool Is Just A Number",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", "Power Up (Intro)", None),
            Track("A2", "Don't You?", None),
        ),
    )
    album = Release(
        discogs_id=25144504,
        title="KABOOM!",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", "Fanfare", 30_000),
            Track("B3", "Don't You?", 225_000),
        ),
    )
    return InMemoryCollection([album, ep])


def test_a_published_duration_does_not_outrank_a_blank_one() -> None:
    # Close enough to the album's 225 s that a ranking by duration would pick it.
    ident = Query(artist="I Fight Dragons", title="Don't You", duration_ms=219_000)

    matches = _owned_twice().match(ident, threshold=0.8)

    assert matches
    assert matches[0].release.discogs_id == 17542006
    assert matches[0].track.position == "A2"


def test_an_untied_tie_prefers_the_earlier_position_across_releases() -> None:
    matches = _owned_twice().match(
        _ident("I Fight Dragons", "Don't You?"), threshold=0.8
    )

    assert matches
    assert matches[0].track.position == "A2"


def test_a_duration_too_far_off_decides_nothing() -> None:
    a = Release(
        discogs_id=8,
        title="Later",
        artist="A Band",
        tracks=(Track("B2", "Song", 400_000),),
    )
    b = Release(
        discogs_id=9,
        title="Earlier",
        artist="A Band",
        tracks=(Track("A1", "Song", 300_000),),
    )
    ident = Query(artist="A Band", title="Song", duration_ms=180_000)

    matches = InMemoryCollection([a, b]).match(ident, threshold=0.8)

    assert matches
    assert matches[0].track.position == "A1"


def test_two_records_with_the_song_are_both_returned() -> None:
    matches = _owned_twice().match(_ident("I Fight Dragons", "Don't You?"), 0.8)

    assert [m.release.discogs_id for m in matches] == [17542006, 25144504]


def test_two_tracks_of_one_record_are_one_reading() -> None:
    sunshower = InMemoryCollection(
        [
            Release(
                discogs_id=10,
                title="Sunshower",
                artist="A Band",
                tracks=(
                    Track("A1", "Summer With You", None),
                    Track("B1", "Summer With You (Live in L.A.)", None),
                ),
            )
        ]
    )

    matches = sunshower.match(_ident("A Band", "Summer With You"), 0.8)

    assert [m.track.position for m in matches] == ["A1"]


def test_a_match_needing_the_qualifier_dropped_says_so() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=11,
                title="Cool Is Just A Number",
                artist="I Fight Dragons",
                tracks=(Track("A4", "Money", None),),
            )
        ]
    )

    matches = collection.match(_ident("The Doors", "Money (Live 1968 Late)"), 0.8)

    assert matches
    assert matches[0].dropped_qualifier
    plain = collection.match(_ident("I Fight Dragons", "Money"), 0.8)
    assert plain
    assert not plain[0].dropped_qualifier


def test_a_track_is_matched_against_its_own_credit() -> None:
    soundtrack = InMemoryCollection(
        [
            Release(
                discogs_id=9713132,
                title="La La Land (Original Motion Picture Soundtrack)",
                artist="Justin Hurwitz",
                tracks=(
                    Track("A1", "Another Day Of Sun", None, ("La La Land Cast",)),
                    Track("A5", "Herman's Habit", None),
                ),
            )
        ]
    )

    performers = soundtrack.match(_ident("La La Land Cast", "Another Day Of Sun"), 0.8)
    assert performers
    assert performers[0].artist_similarity == 1.0

    composer = soundtrack.match(_ident("Justin Hurwitz", "Herman's Habit"), 0.8)
    assert composer
    assert composer[0].artist_similarity == 1.0


def test_a_track_credit_never_loses_to_the_release_credit() -> None:
    release = Release(
        discogs_id=12,
        title="AlbumSession",
        artist="A Band",
        tracks=(Track("A1", "Song", None, ("A Guest",)),),
    )

    matches = InMemoryCollection([release]).match(_ident("A Band", "Song"), 0.8)

    assert matches
    assert matches[0].artist_similarity == 1.0


def test_a_credit_agrees_across_the_forms_a_catalogue_writes_it_in() -> None:
    for written, credited in [
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("Sly & The Family Stone", "Sly and the Family Stone"),
        ("Beyoncé", "Beyonce"),
        ("Sigur Rós", "Sigur Ros"),
    ]:
        shelf = InMemoryCollection(
            [
                Release(
                    discogs_id=1,
                    title="AlbumSession",
                    artist=credited,
                    tracks=(Track("A1", "Song", 180000),),
                )
            ]
        )

        matches = shelf.match(_ident(written, "Song"), threshold=0.7)

        assert matches, written
        assert matches[0].artist_similarity == 1.0, written


def test_a_credit_naming_another_act_still_disagrees() -> None:
    matches = _collection().match(_ident("Simon and Garfunkel", "Money"), threshold=0.7)

    assert matches
    assert matches[0].artist_similarity < 0.5
