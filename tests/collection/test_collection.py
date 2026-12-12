import pytest

from now_spinning.collection.collection import InMemoryCollection, Query
from now_spinning.collection.release import Release, Track, TrackRef
from now_spinning.collection.titles import TitleForm
from now_spinning.collection.work import WorkFacts, WorkName


def test_an_exact_title_finds_the_track() -> None:
    readings = _collection().find(_query("Pink Floyd", "Money"), threshold=0.7)
    assert readings
    assert readings[0].release.discogs_id == 123456
    assert readings
    assert readings[0].track.position == "B1"
    assert readings
    assert readings[0].title_similarity >= 0.7


def test_a_fuzzy_find_tolerates_minor_differences() -> None:
    readings = _collection().find(_query("Pink Floyd", "Breathe"), threshold=0.6)
    assert readings
    assert readings[0].track.position == "A2"


def test_nothing_below_the_threshold_is_found() -> None:
    readings = _collection().find(
        _query("Completely Different", "Unrelated Song"), threshold=0.7
    )
    assert not readings


def test_a_find_picks_the_correct_release_among_many() -> None:
    readings = _collection().find(_query("The Beatles", "Come Together"), threshold=0.7)
    assert readings
    assert readings[0].release.discogs_id == 999


def test_featured_artist_list_still_agrees_with_the_primary_credit() -> None:
    readings = _collection().find(
        _query("Pink Floyd, Harrison Sands, Tyler Coolidge, Hooligan Lou", "Money"),
        threshold=0.7,
    )
    assert readings
    assert readings[0].track.position == "B1"


def test_containment_requires_whole_words() -> None:
    readings = _collection().find(
        _query("Pink Floydian Slip Collective", "Unrelated Song"), threshold=0.7
    )
    assert not readings


def test_title_variant_resolved_by_identified_duration() -> None:
    readings = _submarine(durations=True).find(
        _query_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "A1"
    readings = _submarine(durations=True).find(
        _query_with_duration("Stuck on the puzzle", 201000), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "B5"


def test_title_variant_tie_without_durations_prefers_earliest() -> None:
    readings = _submarine().find(
        _query_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "A1"


def test_explicit_variant_title_beats_the_base_track() -> None:
    readings = _submarine().find(
        _query_with_duration("Stuck on the Puzzle (Intro)", 53000), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "A1"
    readings = _submarine().find(
        _query_with_duration("Piledriver Waltz", None), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "B6"


def test_a_tie_defers_to_the_preferred_track_ref() -> None:
    collection = _submarine()
    readings = collection.find(
        _query_with_duration("Stuck On The Puzzle", 210000),
        threshold=0.7,
        preferred_track_ref=_at(collection, "B5"),
    )
    assert readings
    assert readings[0].track.position == "B5"


def test_duration_evidence_beats_the_preferred_track_ref() -> None:
    collection = _submarine(durations=True)
    readings = collection.find(
        _query_with_duration("Stuck on the puzzle", 53000),
        threshold=0.7,
        preferred_track_ref=_at(collection, "B5"),
    )
    assert readings
    assert readings[0].track.position == "A1"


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


def _query_with_duration(title: str, duration_ms: int | None) -> Query:
    return Query(artist="Alex Turner", title=title, duration_ms=duration_ms)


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
def test_a_credited_source_work_finds_the_compilation_track(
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

    readings = collection.find(
        _query("Joe Hisaishi, Royal Philharmonic Orchestra", query), threshold=0.7
    )

    assert readings
    assert readings[0].track.position == position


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

    readings = collection.find(_query("A Band", query), threshold=0.7)

    assert not readings


@pytest.mark.parametrize(
    "query",
    [
        "Nausicaa Main Theme - Nausicaa Of The Valley Of The Wind",
        "Nausicaa Main Theme (Nausicaa Of The Valley Of The Wind)",
    ],
    ids=["after-a-dash", "parenthesized"],
)
def test_a_qualifier_naming_the_work_finds_the_track_named_for_it(
    query: str,
) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=35860810,
                title="A Symphonic Celebration",
                artist="Joe Hisaishi, Royal Philharmonic Orchestra",
                tracks=(
                    Track("A1", "Nausicaä Of The Valley Of The Wind", None),
                    Track("A2", "Kiki’s Delivery Service", None),
                ),
            )
        ]
    )

    readings = collection.find(_query("Owaru", query), threshold=0.8)

    assert readings
    assert readings[0].track.position == "A1"
    assert readings[0].title_similarity == 1.0
    assert readings[0].title_form is TitleForm.QUALIFIER


@pytest.mark.parametrize(
    "query",
    ["Take Me Home - Reprise", "Take Me Home (Radio Edit)"],
    ids=["one-word", "two-words"],
)
def test_a_short_qualifier_does_not_find_a_track_named_for_it(query: str) -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=1,
                title="An Album",
                artist="A Band",
                tracks=(Track("A1", "Reprise", None), Track("A2", "Radio Edit", None)),
            )
        ]
    )

    readings = collection.find(_query("A Band", query), threshold=0.8)

    assert not readings


def test_a_base_naming_a_track_exactly_beats_a_qualifier_naming_another() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=3,
                title="The Phantom Of The Opera",
                artist="Andrew Lloyd Webber",
                tracks=(
                    Track("A1", "Overture", None),
                    Track("A3", "The Phantom Of The Opera", None),
                ),
            )
        ]
    )

    readings = collection.find(
        _query("Andrew Lloyd Webber", "Overture - The Phantom Of The Opera"), 0.8
    )

    assert readings
    assert readings[0].track.position == "A1"
    assert readings[0].title_form is TitleForm.UNQUALIFIED


def test_a_qualifier_shared_across_a_release_finds_no_track_on_it() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=2,
                title="Sunshower",
                artist="Bowen Ricketts",
                tracks=(
                    Track("B2", "L.A. (Live in L.A.)", None),
                    Track("B3", "Let Me Hold You (Live in L.A.)", None),
                ),
            )
        ]
    )

    readings = collection.find(_query("Bowen Ricketts", "Alright (Live in L.A.)"), 0.8)

    assert not readings


def test_a_reading_records_whether_the_title_was_matched_whole() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=3,
                title="Nocturnes",
                artist="Chopin",
                tracks=(Track("A1", "Nocturne (Op. 9 No. 2)", None),),
            )
        ]
    )

    whole = collection.find(_query("Chopin", "Nocturne (Op. 9 No. 2)"), 0.8)
    variant = collection.find(_query("A Band", "Nocturne"), 0.8)

    assert whole and whole[0].matched_whole
    assert variant and variant[0].title_similarity == 1.0
    assert not variant[0].matched_whole


def test_a_track_is_found_by_one_of_its_works_other_names() -> None:
    collection = _ghibli_known_as(WorkName("風の谷のナウシカ", unambiguous=True))

    readings = collection.find(_query("Tokyo Orchestra", "風の谷のナウシカ"), 0.8)

    assert readings
    assert readings[0].track.position == "A1"
    assert readings[0].title_similarity == 1.0
    assert readings[0].found_as == "風の谷のナウシカ"


def test_a_name_shared_with_other_works_finds_no_track() -> None:
    collection = _ghibli_known_as(WorkName("風の谷のナウシカ", unambiguous=False))

    readings = collection.find(_query("Tokyo Orchestra", "風の谷のナウシカ"), 0.8)

    assert not readings


def test_a_track_found_by_its_title_records_no_other_name() -> None:
    collection = _ghibli_known_as(WorkName("風の谷のナウシカ", unambiguous=True))

    readings = collection.find(
        _query("Joe Hisaishi", "Nausicaä Of The Valley Of The Wind"), 0.8
    )

    assert readings
    assert readings[0].found_as is None


def test_an_other_name_answers_only_where_it_scores_higher_than_the_title() -> None:
    collection = _ghibli_known_as(WorkName("Nausicaa Of The Valley", unambiguous=True))

    readings = collection.find(
        _query("Joe Hisaishi", "Nausicaa Of The Valley Of The Wind"), 0.8
    )

    assert readings
    assert readings[0].found_as is None


def _ghibli_known_as(*names: WorkName) -> InMemoryCollection:
    return InMemoryCollection(
        [
            Release(
                discogs_id=35860810,
                title="A Symphonic Celebration",
                artist="Joe Hisaishi, Royal Philharmonic Orchestra",
                tracks=(
                    Track(
                        "A1",
                        "Nausicaä Of The Valley Of The Wind",
                        None,
                        work=WorkFacts(unambiguous=True, names=names),
                    ),
                    Track("A2", "Kiki’s Delivery Service", None),
                ),
            )
        ]
    )


def test_a_lent_length_ranks_no_reading_out() -> None:
    published = Release(
        discogs_id=1,
        title="Studio",
        artist="Artist",
        tracks=(Track("A1", "Same Song", 210_000),),
    )
    lent = Release(
        discogs_id=2,
        title="Compilation",
        artist="Artist",
        tracks=(Track("A1", "Same Song", 310_000, duration_learned=True),),
    )
    collection = InMemoryCollection([published, lent])

    readings = collection.find(
        Query(artist="Artist", title="Same Song", duration_ms=212_000), 0.8
    )

    assert [reading.release.discogs_id for reading in readings] == [1, 2]


def test_the_performers_credit_still_finds_the_composers_release() -> None:
    readings = _la_la_land().find(
        _query(
            "Emma Stone, Callie Hernandez, Sonoya Mizuno, Jessica Rothe",
            "Someone In The Crowd",
        ),
        threshold=0.7,
    )

    assert readings
    assert readings[0].track.position == "A2"


def test_an_exact_artist_does_not_carry_a_title_naming_no_track() -> None:
    readings = _la_la_land().find(_query("Justin Hurwitz", "Credits"), threshold=0.7)

    assert not readings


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


def test_artist_agreement_separates_releases_sharing_a_title() -> None:
    covered_release = Release(
        discogs_id=2,
        title="Covers",
        artist="A Tribute Band",
        tracks=(Track("A1", "Money", None),),
    )
    collection = InMemoryCollection([covered_release, _release()])

    readings = collection.find(_query("Pink Floyd", "Money"), threshold=0.7)

    assert readings
    assert readings[0].release.discogs_id == 123456


def test_a_title_ties_its_own_spelling_without_parentheses() -> None:
    night_train_release = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B3", "I Got It Bad (And That Ain't Good)", None),),
    )
    ellington_release = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("C4", "I Got It Bad And That Ain't Good", None),),
    )
    collection = InMemoryCollection([ellington_release, night_train_release])

    plain_query = _query("The Oscar Peterson Trio", "I Got It Bad And That Ain't Good")
    readings = collection.find(plain_query, threshold=0.7)
    assert readings
    assert readings[0].release.discogs_id == 5179490
    assert readings[0].title_similarity == 1.0

    parenthesized_query = _query("Duke Ellington", "I Got It Bad (And That Ain't Good)")
    readings = collection.find(parenthesized_query, threshold=0.7)
    assert readings
    assert readings[0].release.discogs_id == 2226368
    assert readings[0].title_similarity == 1.0


@pytest.mark.parametrize("label", ["Bonus Track - ", "Bonus Track: ", "Bonus - "])
def test_a_bonus_label_is_no_part_of_the_title(label: str) -> None:
    release = Release(
        discogs_id=1,
        title="The Collection",
        artist="Couch",
        tracks=(Track("B5", f"{label}Alright (Live at the Record Co.)", None),),
    )

    (reading,) = InMemoryCollection([release]).find(_query("Couch", "Alright"), 0.8)

    assert reading.title_similarity == 1.0


def test_a_medley_is_found_where_the_query_or_the_track_names_one_part() -> None:
    medley_collection = InMemoryCollection(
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

    readings = medley_collection.find(
        _query("Justin Hurwitz", "Epilogue"), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "B6"

    readings = medley_collection.find(
        _query("Justin Hurwitz", "It's Over / Engagement Party"), threshold=0.7
    )
    assert readings
    assert readings[0].track.position == "B4"
    assert readings[0].medley_part == 1


def test_a_track_found_whole_is_not_a_medley_part() -> None:
    readings = _collection().find(_query("Pink Floyd", "Money"), threshold=0.7)

    assert readings
    assert readings[0].medley_part is None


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

    assert collection.find(_query("A Band", "11"), threshold=0.7) == ()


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

    readings = collection.find(_query(query_artist, query_title), 0.8)

    assert readings
    assert readings[0].title_similarity == 1.0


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
def test_a_qualifier_is_dropped_from_the_query_or_the_track(
    query: str, listed: str
) -> None:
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

    readings = collection.find(_query("I Fight Dragons", query), 0.8)

    assert readings
    assert readings[0].track.position == "A3"


@pytest.mark.parametrize(
    "query",
    [
        "Alright (Live)",
        "Alright (Live) - The Sweater Sessions",
        "Alright - Live at KEXP",
        "Alright - Live 1999",
        "Alright (Live at KEXP) - 2011 Remaster",
    ],
)
@pytest.mark.parametrize(
    "live_title", ["Alright (Live in L.A.)", "Alright (Live in L.A.) (2011 Remaster)"]
)
def test_a_live_title_finds_the_live_take_whatever_the_venue(
    query: str, live_title: str
) -> None:
    release = _release_of("Alright", live_title)

    (reading,) = InMemoryCollection([release]).find(_query("Couch", query), 0.8)

    assert reading.track.title == live_title


def test_a_live_title_finds_the_studio_take_where_there_is_no_live_one() -> None:
    release = _release_of("Alright")

    (reading,) = InMemoryCollection([release]).find(
        _query("Couch", "Alright - Live at KEXP"), 0.8
    )

    assert reading.track.title == "Alright"


def test_a_live_title_finds_a_live_album_listing_its_tracks_by_title_alone() -> None:
    live_album = _release_of("Alright", discogs_id=2)
    deluxe = _release_of("Alright", "Alright (Live in L.A.)", discogs_id=3)

    readings = InMemoryCollection([live_album, deluxe]).find(
        _query("Couch", "Alright (Live at Budokan)"), 0.8
    )

    assert {reading.release.discogs_id for reading in readings} == {2, 3}


def test_a_live_title_finds_its_own_artists_studio_take_over_anothers_live_one() -> (
    None
):
    couchs = _release_of("Money", discogs_id=2)
    anothers = _release_of("Money (Live in L.A.)", discogs_id=3, artist="Somebody Else")

    (reading,) = InMemoryCollection([couchs, anothers]).find(
        _query("Couch", "Money (Live at KEXP)"), 0.8
    )

    assert reading.release.discogs_id == 2


def test_two_live_takes_of_different_songs_do_not_match() -> None:
    release = _release_of("Hell (Live in L.A.)")

    assert not InMemoryCollection([release]).find(
        _query("Couch", "Help (Live at KEXP)"), 0.8
    )


def _release_of(*titles: str, discogs_id: int = 1, artist: str = "Couch") -> Release:
    return Release(
        discogs_id=discogs_id,
        title="Title",
        artist=artist,
        tracks=tuple(
            Track(f"A{number}", title, None) for number, title in enumerate(titles, 1)
        ),
    )


def test_a_published_duration_does_not_outrank_a_blank_one() -> None:
    # Close enough to KABOOM!'s 225 s that a ranking by duration would pick it.
    query = Query(artist="I Fight Dragons", title="Don't You", duration_ms=219_000)

    readings = _owned_twice().find(query, threshold=0.8)

    assert readings
    assert readings[0].release.discogs_id == 17542006
    assert readings[0].track.position == "A2"


def test_an_untied_tie_prefers_the_earlier_position_across_releases() -> None:
    readings = _owned_twice().find(
        _query("I Fight Dragons", "Don't You?"), threshold=0.8
    )

    assert readings
    assert readings[0].track.position == "A2"


def test_a_duration_too_far_off_decides_nothing() -> None:
    later_release = Release(
        discogs_id=8,
        title="Later",
        artist="A Band",
        tracks=(Track("B2", "Song", 400_000),),
    )
    earlier_release = Release(
        discogs_id=9,
        title="Earlier",
        artist="A Band",
        tracks=(Track("A1", "Song", 300_000),),
    )
    query = Query(artist="A Band", title="Song", duration_ms=180_000)

    readings = InMemoryCollection([later_release, earlier_release]).find(
        query, threshold=0.8
    )

    assert readings
    assert readings[0].track.position == "A1"


def test_two_releases_with_the_title_are_both_returned() -> None:
    readings = _owned_twice().find(_query("I Fight Dragons", "Don't You?"), 0.8)

    assert [reading.release.discogs_id for reading in readings] == [17542006, 25144504]


def _owned_twice() -> InMemoryCollection:
    ep_release = Release(
        discogs_id=17542006,
        title="Cool Is Just A Number",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", "Power Up (Intro)", None),
            Track("A2", "Don't You?", None),
        ),
    )
    kaboom_release = Release(
        discogs_id=25144504,
        title="KABOOM!",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", "Fanfare", 30_000),
            Track("B3", "Don't You?", 225_000),
        ),
    )
    return InMemoryCollection([kaboom_release, ep_release])


def test_two_tracks_of_one_release_are_one_reading() -> None:
    sunshower_collection = InMemoryCollection(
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

    readings = sunshower_collection.find(_query("A Band", "Summer With You"), 0.8)

    assert [reading.track.position for reading in readings] == ["A1"]


def test_two_timed_tracks_of_one_release_are_one_reading() -> None:
    sunshower_collection = InMemoryCollection(
        [
            Release(
                discogs_id=10,
                title="Sunshower",
                artist="A Band",
                tracks=(
                    Track("A1", "Summer With You", 200_000),
                    Track("B1", "Summer With You (Live)", 205_000),
                ),
            )
        ]
    )

    readings = sunshower_collection.find(
        Query(artist="A Band", title="Summer With You", duration_ms=201_000), 0.8
    )

    assert [
        (reading.release.discogs_id, reading.track.position) for reading in readings
    ]
    assert [reading.track.position for reading in readings] == ["A1"]


def test_the_preferred_track_ref_orders_what_duration_ties() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=10,
                title="Sunshower",
                artist="A Band",
                tracks=(
                    Track("A1", "Summer With You", 200_000),
                    Track("B1", "Summer With You (Live)", 200_000),
                ),
            )
        ]
    )

    readings = collection.find(
        Query(artist="A Band", title="Summer With You", duration_ms=201_000),
        0.8,
        preferred_track_ref=_at(collection, "B1"),
    )

    assert [reading.track.position for reading in readings] == ["B1"]


def _at(collection: InMemoryCollection, position: str) -> TrackRef:
    release = collection.releases[0]
    track = next(track for track in release.tracks if track.position == position)
    return release.track_ref(track)


def test_a_reading_needing_the_qualifier_dropped_says_so() -> None:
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

    readings = collection.find(_query("The Doors", "Money (Live 1968 Late)"), 0.8)

    assert readings
    assert readings[0].title_form is TitleForm.UNQUALIFIED
    plain_readings = collection.find(_query("I Fight Dragons", "Money"), 0.8)
    assert plain_readings
    assert plain_readings[0].title_form is TitleForm.AS_GIVEN


def test_a_track_is_scored_against_its_own_credit() -> None:
    soundtrack_collection = InMemoryCollection(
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

    performer_readings = soundtrack_collection.find(
        _query("La La Land Cast", "Another Day Of Sun"), 0.8
    )
    assert performer_readings
    assert performer_readings[0].artist_similarity == 1.0

    composer_readings = soundtrack_collection.find(
        _query("Justin Hurwitz", "Herman's Habit"), 0.8
    )
    assert composer_readings
    assert composer_readings[0].artist_similarity == 1.0


def test_a_track_credit_never_loses_to_the_release_credit() -> None:
    release = Release(
        discogs_id=12,
        title="Release",
        artist="A Band",
        tracks=(Track("A1", "Song", None, ("A Guest",)),),
    )

    readings = InMemoryCollection([release]).find(_query("A Band", "Song"), 0.8)

    assert readings
    assert readings[0].artist_similarity == 1.0


def test_a_credit_agrees_across_the_forms_a_catalogue_writes_it_in() -> None:
    for written, credited in [
        ("Simon & Garfunkel", "Simon and Garfunkel"),
        ("Sly & The Family Stone", "Sly and the Family Stone"),
        ("Beyoncé", "Beyonce"),
        ("Sigur Rós", "Sigur Ros"),
    ]:
        collection = InMemoryCollection(
            [
                Release(
                    discogs_id=1,
                    title="Release",
                    artist=credited,
                    tracks=(Track("A1", "Song", 180000),),
                )
            ]
        )

        readings = collection.find(_query(written, "Song"), threshold=0.7)

        assert readings, written
        assert readings[0].artist_similarity == 1.0, written


def test_a_credit_naming_another_act_still_disagrees() -> None:
    readings = _collection().find(_query("Simon and Garfunkel", "Money"), threshold=0.7)

    assert readings
    assert readings[0].artist_similarity < 0.5


def _collection() -> InMemoryCollection:
    other_release = Release(
        discogs_id=999,
        title="Abbey Road",
        artist="The Beatles",
        tracks=(Track("A1", "Come Together", 259000),),
    )
    return InMemoryCollection([_release(), other_release])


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


def _query(artist: str, title: str) -> Query:
    return Query(artist=artist, title=title)
