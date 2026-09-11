import pytest

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.release import Release, Track, TrackRef
from now_spinning.identify.identification import Identification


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
    # An identification credits every featured artist; the Discogs release credits only
    # the primary. A real miss scored 0.67 against a 0.7 bar.
    matches = _collection().match(
        _ident("Pink Floyd, Harrison Sands, Tyler Coolidge, Hooligan Lou", "Money"),
        threshold=0.7,
    )
    assert matches
    assert matches[0].track.position == "B1"


def test_containment_requires_whole_words() -> None:
    # "Pink" inside another credit must not read as a full artist match
    # ("Pink Floydian Slip" is not Pink Floyd).
    matches = _collection().match(
        _ident("Pink Floydian Slip Collective", "Unrelated Song"), threshold=0.7
    )
    assert not matches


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
    matches = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 53000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "A1"
    # The full-length recording still resolves to the full track.
    matches = _submarine(durations=True).match(
        _ident_with_duration("Stuck on the puzzle", 201000), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "B5"


def test_title_variant_tie_without_durations_prefers_earliest() -> None:
    # The real Submarine EP has no Discogs durations: the tie falls back to
    # tracklist order (intros precede their full siblings).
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
    # Confirming B5 mid-side: the title tie must not flip context to A1.
    collection = _submarine()
    matches = collection.match(
        _ident_with_duration("Stuck On The Puzzle", 210000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert matches
    assert matches[0].track.position == "B5"


def test_duration_evidence_beats_the_context_hint() -> None:
    # A 53s recording is the intro no matter where the playhead thinks it is.
    collection = _submarine(durations=True)
    matches = collection.match(
        _ident_with_duration("Stuck on the puzzle", 53000),
        threshold=0.7,
        prefer=_at(collection, "B5"),
    )
    assert matches
    assert matches[0].track.position == "A1"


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
    matches = _ghibli().match(
        _ident(
            "Joe Hisaishi, Royal Philharmonic Orchestra",
            "One Summer's Day (The Name of Life) "
            "(Japanese Version / from 'Spirited Away')",
        ),
        threshold=0.7,
    )

    assert matches
    assert matches[0].track.position == "D1"


def test_a_source_work_credited_after_a_dash_matches_too() -> None:
    # The same credit, set off by a spaced dash rather than parentheses.
    tracks = (
        Track("A1", 1, "Nausicaä Of The Valley Of The Wind", None),
        Track("A2", 2, "Kiki’s Delivery Service", None),
    )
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
        _ident(
            "Joe Hisaishi, Royal Philharmonic Orchestra",
            "The Legend of the Wind - from 'Nausicaä of the Valley of the Wind'",
        ),
        threshold=0.7,
    )

    assert matches
    assert matches[0].track.position == "A1"


def test_a_dashed_venue_qualifier_is_not_a_source_work_either() -> None:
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

    matches = collection.match(
        _ident("A Band", "Take Me Home - Live from Wembley"), threshold=0.7
    )

    assert not matches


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

    matches = collection.match(
        _ident("A Band", "Take Me Home (Live from Wembley)"), threshold=0.7
    )

    assert not matches


# -- a soundtrack's two credits disagree ---------------------------------------


def _la_la_land() -> InMemoryCollection:
    # Discogs credits the composer; the identifier credits each cue's singers.
    tracks = (
        Track("A1", 1, "Another Day Of Sun", None),
        Track("A2", 2, "Someone In The Crowd", None),
        Track("A6", 6, "City Of Stars", None),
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
    # A real session: a confident (100) identification of A2 credited to the
    # four singers, against a release credited to the composer.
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
    # The same session: a cue titled "Credits", from a deluxe edition of the
    # same score, whose composer credit is exact. Averaged with the artist it
    # scored 0.70 against "City Of Stars" and seeded the wrong track.
    matches = _la_la_land().match(_ident("Justin Hurwitz", "Credits"), threshold=0.7)

    assert not matches


def test_artist_agreement_separates_releases_sharing_a_title() -> None:
    covered = Release(
        discogs_id=2,
        title="Covers",
        artist="A Tribute Band",
        tracks=(Track("A1", 1, "Money", None),),
    )
    collection = InMemoryCollection([covered, _release()])

    matches = collection.match(_ident("Pink Floyd", "Money"), threshold=0.7)

    assert matches
    assert matches[0].release.discogs_id == 123456


def test_a_title_ties_its_own_spelling_without_parentheses() -> None:
    # A real session: two records on the shelf list the same standard, one
    # as "I Got It Bad (And That Ain't Good)" and the other without the
    # parentheses. The identifier wrote it without them, and the exact
    # spelling on the record that was not playing outscored the record that
    # was by three hundredths, before artist agreement could choose.
    night_train = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B3", 9, "I Got It Bad (And That Ain't Good)", None),),
    )
    ellington = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("C4", 14, "I Got It Bad And That Ain't Good", None),),
    )
    collection = InMemoryCollection([ellington, night_train])

    plain = _ident("The Oscar Peterson Trio", "I Got It Bad And That Ain't Good")
    matches = collection.match(plain, threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 5179490
    assert matches[0].similarity == 1.0

    # And with the spellings the other way round.
    parenthesized = _ident("Duke Ellington", "I Got It Bad (And That Ain't Good)")
    matches = collection.match(parenthesized, threshold=0.7)
    assert matches
    assert matches[0].release.discogs_id == 2226368
    assert matches[0].similarity == 1.0


def test_a_medley_matches_when_either_side_names_one_part() -> None:
    # A real session: the identifier answered "Epilogue" at confidence 100
    # against a tracklist listing "Epilogue / The End", and scored whole the
    # two miss each other (0.62 against a 0.7 bar).
    medley = InMemoryCollection(
        [
            Release(
                discogs_id=9713132,
                title="La La Land (Original Motion Picture Soundtrack)",
                artist="Justin Hurwitz",
                tracks=(
                    Track("B4", 4, "Engagement Party", None),
                    Track("B6", 6, "Epilogue / The End", None),
                ),
            )
        ]
    )

    # The tracklist names the medley, the identifier one part of it.
    matches = medley.match(_ident("Justin Hurwitz", "Epilogue"), threshold=0.7)
    assert matches
    assert matches[0].track.position == "B6"

    # And the other way round: the identifier names the medley, Discogs one
    # part. This one scraped over the bar at 0.73 before.
    matches = medley.match(
        _ident("Justin Hurwitz", "It's Over / Engagement Party"), threshold=0.7
    )
    assert matches
    assert matches[0].track.position == "B4"


def test_a_slash_inside_a_word_does_not_split_a_title() -> None:
    # Only a spaced slash joins a medley's parts, so a title that merely
    # contains one stays whole.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=5,
                title="Singles",
                artist="A Band",
                tracks=(Track("A1", 1, "9/11", None),),
            )
        ]
    )

    assert collection.match(_ident("A Band", "11"), threshold=0.7) == ()


def test_a_typographic_apostrophe_matches_an_ascii_one() -> None:
    # Discogs and the identifier each write a title with whichever quote
    # their source preferred. On a short title the difference alone cost
    # 0.07 of similarity, for a character nobody hears.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=6,
                title="Soundtrack",
                artist="Justin Hurwitz",
                tracks=(Track("A5", 5, "Herman's Habit", None),),
            )
        ]
    )

    matches = collection.match(_ident("Justin Hurwitz", "Herman’s Habit"), 0.8)

    assert matches
    assert matches[0].similarity == 1.0


def test_a_typographic_apostrophe_matches_in_an_artist_too() -> None:
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=7,
                title="Album",
                artist="Sinead O'Connor",
                tracks=(Track("A1", 1, "Troy", None),),
            )
        ]
    )

    matches = collection.match(_ident("Sinead O’Connor", "Troy"), 0.8)

    assert matches


def test_a_trailing_qualifier_on_the_query_is_dropped_too() -> None:
    # A real session: the identifier answered "The Faster the Treadmill (EP
    # Version)" at confidence 100 against a tracklist's "The Faster The
    # Treadmill...". A qualifier is stripped from a track title already, and
    # either side may be the one carrying it.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=17542006,
                title="Cool Is Just A Number",
                artist="I Fight Dragons",
                tracks=(Track("A3", 3, "The Faster The Treadmill...", None),),
            )
        ]
    )

    matches = collection.match(
        _ident("I Fight Dragons", "The Faster the Treadmill (EP Version)"), 0.8
    )

    assert matches
    assert matches[0].track.position == "A3"


@pytest.mark.parametrize(
    "query,listed",
    [
        ("The Faster the Treadmill - EP Version", "The Faster The Treadmill..."),
        ("The Faster the Treadmill", "The Faster The Treadmill... - EP Version"),
    ],
    ids=["on-the-query", "on-the-track"],
)
def test_a_dashed_qualifier_is_a_qualifier_on_either_side(
    query: str, listed: str
) -> None:
    # One grammar for a qualifier, wherever it is read: a spaced dash sets
    # one off like parentheses do, so the relaxed pass drops it from a query
    # and a tracklist title answers to its base without it.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=17542006,
                title="Cool Is Just A Number",
                artist="I Fight Dragons",
                tracks=(Track("A3", 3, listed, None),),
            )
        ]
    )

    matches = collection.match(_ident("I Fight Dragons", query), 0.8)

    assert matches
    assert matches[0].track.position == "A3"


# -- one recording, two releases on the shelf ---------------------------------


def _owned_twice() -> InMemoryCollection:
    # A real pair: the same recording on an EP that publishes no durations
    # and on an album that does.
    ep = Release(
        discogs_id=17542006,
        title="Cool Is Just A Number",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", 1, "Power Up (Intro)", None),
            Track("A2", 2, "Don't You?", None),
        ),
    )
    album = Release(
        discogs_id=25144504,
        title="KABOOM!",
        artist="I Fight Dragons",
        tracks=(
            Track("A1", 1, "Fanfare", 30_000),
            Track("B3", 11, "Don't You?", 225_000),
        ),
    )
    return InMemoryCollection([album, ep])


def test_a_published_duration_does_not_outrank_a_blank_one() -> None:
    # The album's 225 s agrees with the identified 219 s, but so would the
    # EP's if Discogs listed it: it is the same recording. Ranking by
    # duration hands the tie to whichever release publishes them.
    ident = Identification(
        title="Don't You",
        artist="I Fight Dragons",
        album=None,
        fingerprint_id="x",
        duration_ms=219_000,
        play_offset_ms=0,
        confidence=94,
    )

    matches = _owned_twice().match(ident, threshold=0.8)

    assert matches
    assert matches[0].release.discogs_id == 17542006
    assert matches[0].track.position == "A2"


def test_an_untied_tie_prefers_the_earlier_position_across_releases() -> None:
    # A side is played from its top, so A2 is likelier under the needle than
    # B3 — and the album is listed first, so scan order would say otherwise.
    matches = _owned_twice().match(
        _ident("I Fight Dragons", "Don't You?"), threshold=0.8
    )

    assert matches
    assert matches[0].track.position == "A2"


def test_a_duration_too_far_off_decides_nothing() -> None:
    # Both contenders publish a duration, and neither is near the identified
    # recording's, so the position decides rather than the closer of two
    # wrong answers.
    a = Release(
        discogs_id=8,
        title="Later",
        artist="A Band",
        tracks=(Track("B2", 5, "Song", 400_000),),
    )
    b = Release(
        discogs_id=9,
        title="Earlier",
        artist="A Band",
        tracks=(Track("A1", 1, "Song", 300_000),),
    )
    ident = Identification(
        title="Song",
        artist="A Band",
        album=None,
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        confidence=90,
    )

    matches = InMemoryCollection([a, b]).match(ident, threshold=0.8)

    assert matches
    assert matches[0].track.position == "A1"


def test_two_records_with_the_song_are_both_returned() -> None:
    # Neither the artist nor the duration separates them, and only what plays
    # next will, so the caller is handed both rather than one guess.
    matches = _owned_twice().match(_ident("I Fight Dragons", "Don't You?"), 0.8)

    assert [m.release.discogs_id for m in matches] == [17542006, 25144504]


def test_two_tracks_of_one_record_are_one_reading() -> None:
    # A title variant is scored against its base on purpose, so a record with
    # the studio takes on one side and the live takes on the other ties every
    # track with its twin. Holding those apart would leave the record
    # permanently undecided, with nothing able to decide it.
    sunshower = InMemoryCollection(
        [
            Release(
                discogs_id=10,
                title="Sunshower",
                artist="A Band",
                tracks=(
                    Track("A1", 1, "Summer With You", None),
                    Track("B1", 2, "Summer With You (Live in L.A.)", None),
                ),
            )
        ]
    )

    matches = sunshower.match(_ident("A Band", "Summer With You"), 0.8)

    assert [m.track.position for m in matches] == ["A1"]


def test_a_match_needing_the_qualifier_dropped_says_so() -> None:
    # The relaxed pass is what lets a truncated tracklist entry match, and it
    # also turns any title ending in a qualifier into a match for the plain
    # one. Acceptance holds such a match to the full confidence bar, so the
    # match has to say it was made that way.
    collection = InMemoryCollection(
        [
            Release(
                discogs_id=11,
                title="Cool Is Just A Number",
                artist="I Fight Dragons",
                tracks=(Track("A4", 4, "Money", None),),
            )
        ]
    )

    matches = collection.match(_ident("The Doors", "Money (Live 1968 Late)"), 0.8)

    assert matches
    assert matches[0].dropped_qualifier
    # And a title that matched as given does not claim it.
    plain = collection.match(_ident("I Fight Dragons", "Money"), 0.8)
    assert plain
    assert not plain[0].dropped_qualifier


def test_a_track_is_matched_against_its_own_credit() -> None:
    # Discogs credits a soundtrack to its composer and each cue to the
    # singers on it, which is who the identifier names.
    soundtrack = InMemoryCollection(
        [
            Release(
                discogs_id=9713132,
                title="La La Land (Original Motion Picture Soundtrack)",
                artist="Justin Hurwitz",
                tracks=(
                    Track("A1", 1, "Another Day Of Sun", None, ("La La Land Cast",)),
                    Track("A5", 5, "Herman's Habit", None),
                ),
            )
        ]
    )

    performers = soundtrack.match(_ident("La La Land Cast", "Another Day Of Sun"), 0.8)
    assert performers
    assert performers[0].artist_similarity == 1.0

    # A track Discogs credits to nobody in particular falls back to the
    # release's own credit.
    composer = soundtrack.match(_ident("Justin Hurwitz", "Herman's Habit"), 0.8)
    assert composer
    assert composer[0].artist_similarity == 1.0


def test_a_track_credit_never_loses_to_the_release_credit() -> None:
    # A track naming a guest, where the identifier names the act.
    release = Release(
        discogs_id=12,
        title="Album",
        artist="A Band",
        tracks=(Track("A1", 1, "Song", None, ("A Guest",)),),
    )

    matches = InMemoryCollection([release]).match(_ident("A Band", "Song"), 0.8)

    assert matches
    assert matches[0].artist_similarity == 1.0


def test_a_credit_agrees_across_the_forms_a_catalogue_writes_it_in() -> None:
    # The two catalogues pick differently between an ampersand and the word it
    # stands for, and one writes the accent the other omits. Neither is
    # audible, and a weak match with no playhead behind it rests on how well
    # the credit agrees, so a full agreement has to survive the spelling.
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
                    title="Album",
                    artist=credited,
                    tracks=(Track("A1", 1, "Song", 180000),),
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
