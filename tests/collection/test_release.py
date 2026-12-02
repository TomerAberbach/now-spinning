import json
from dataclasses import asdict, fields, replace
from typing import Any

import pytest

from now_spinning.collection.release import (
    Company,
    Personnel,
    Release,
    Track,
    VinylFormat,
    as_cached,
    as_entry,
    from_cached,
    parse_side,
    release_of,
    releases_in,
)
from now_spinning.collection.work import WorkFacts, WorkName
from now_spinning.journal.entries import CollectionRelease
from now_spinning.journal.reader import Line


def test_parse_side_letter_positions() -> None:
    assert parse_side("A1") == "A"
    assert parse_side("B2") == "B"
    assert parse_side("C3") == "C"
    assert parse_side("b12") == "B"


def test_parse_side_missing() -> None:
    assert parse_side("1") == ""
    assert parse_side("") == ""


def test_a_release_credited_to_no_one_artist_is_named_by_its_title_alone() -> None:
    credited = Release(discogs_id=1, title="Moanin'", artist="Art Blakey")
    compilation = Release(discogs_id=2, title="Saturday Night Fever", artist=None)

    assert credited.name == 'Art Blakey — "Moanin\'"'
    assert compilation.name == '"Saturday Night Fever"'


def test_a_side_ends_where_the_tracklist_turns_to_another_side() -> None:
    interleaved = Release(
        discogs_id=1,
        title="Record",
        artist="Artist",
        tracks=(
            Track("A1", "One"),
            Track("A2", "Two"),
            Track("B1", "Three"),
            Track("A3", "Four"),
        ),
    )
    one, two, three, four = interleaved.tracks

    assert interleaved.next_on_side(one) == two
    assert interleaved.next_on_side(two) is None
    assert interleaved.next_on_side(three) is None
    assert interleaved.next_on_side(four) is None


@pytest.mark.parametrize(
    ("position", "next_position", "on_side"),
    [("A1", "2", True), ("1", "2", True), ("1", "B1", False)],
)
def test_a_track_with_no_side_is_on_the_current_side(
    position: str, next_position: str, on_side: bool
) -> None:
    release = Release(
        discogs_id=1,
        title="Record",
        artist="Artist",
        tracks=(Track(position, "One"), Track(next_position, "Two")),
    )

    next_track = release.next_on_side(release.tracks[0])

    assert (next_track is not None) is on_side


def test_the_earlier_tracks_on_a_side_exclude_the_other_sides() -> None:
    release = Release(
        discogs_id=1,
        title="Record",
        artist="Artist",
        tracks=(
            Track("A1", "One"),
            Track("B1", "Two"),
            Track("B2", "Three"),
            Track("B3", "Four"),
        ),
    )
    _, b1, b2, b3 = release.tracks

    assert release.earlier_on_side(b3) == (b1, b2)


def test_a_track_with_no_letter_is_on_the_side_of_the_track_before_it() -> None:
    release = Release(
        discogs_id=1,
        title="Record",
        artist="Artist",
        tracks=(
            Track("A1", "One", 60_000),
            Track("2", "Two", 60_000),
            Track("A3", "Three", 60_000),
            Track("B1", "Four", 60_000),
            Track("5", "Five", 60_000),
        ),
    )

    assert release.sides == ("A", "B")
    assert release.side_duration_ms("A") == 180_000
    assert release.next_on_side(release.tracks[1]) == release.tracks[2]


def test_a_track_is_credited_to_its_own_artists_or_else_the_release_s() -> None:
    credited = Track("A1", "One", artists=("Guest", "Host"))
    release = Release(
        discogs_id=1,
        title="Record",
        artist="Artist",
        tracks=(credited, Track("A2", "Two")),
    )

    assert [release.credit(track) for track in release.tracks] == [
        "Guest, Host",
        "Artist",
    ]


def test_a_track_is_found_by_its_position() -> None:
    release = Release(
        discogs_id=1, title="Record", artist="Artist", tracks=(Track("A1", "One"),)
    )

    assert release.track_at("A1") == release.tracks[0]
    assert release.track_at("B1") is None


def test_a_journal_s_releases_are_each_as_its_latest_entry_lists_it() -> None:
    first = Release(discogs_id=1, title="Record", artist="Artist")
    other = Release(discogs_id=2, title="Other", artist="Artist")
    retitled = replace(first, title="Record (Remastered)")

    releases = releases_in(
        Line(float(t), as_entry(release))
        for t, release in enumerate((first, other, retitled))
    )

    assert releases == {1: retitled, 2: other}


def test_a_journal_s_releases_are_in_the_order_each_was_last_listed() -> None:
    first = Release(discogs_id=1, title="Record", artist="Artist")
    other = Release(discogs_id=2, title="Other", artist="Artist")

    releases = releases_in(
        Line(float(t), as_entry(release))
        for t, release in enumerate((first, other, first))
    )

    assert list(releases.values()) == [other, first]


LP = VinylFormat(sides=2)
SEVEN_INCH = VinylFormat(sides=2, diameter_in=7)


@pytest.mark.parametrize(
    "formats,side,pressed_in",
    [
        ((LP, SEVEN_INCH), "B", LP),
        ((LP, SEVEN_INCH), "C", SEVEN_INCH),
        ((VinylFormat(sides=1), SEVEN_INCH), "B", SEVEN_INCH),
        ((LP,), "D", LP),
        ((), "A", None),
        ((LP,), "E", None),
    ],
    ids=[
        "on the first format",
        "on the next format",
        "after a single-sided record",
        "past the sides the formats count",
        "no format listed",
        "no such side",
    ],
)
def test_a_side_is_pressed_in_the_format_that_counts_it(
    formats: tuple[VinylFormat, ...], side: str, pressed_in: VinylFormat | None
) -> None:
    release = Release(
        discogs_id=1,
        title="Breakfast",
        artist="Lawrence",
        tracks=tuple(Track(position=f"{s}1", title=s) for s in "ABCD"),
        formats=formats,
    )

    assert release.format_of(side) == pressed_in


def test_the_cache_codec_round_trips_every_field() -> None:
    release = _release_with_every_field()
    cached = as_cached(release)

    assert set(cached) == {dataclass_field.name for dataclass_field in fields(Release)}
    assert from_cached(cached) == release


def test_a_cache_entry_from_before_a_field_existed_still_reads() -> None:
    cached = as_cached(_release_with_every_field())
    for field in (
        "genres",
        "styles",
        "year",
        "original_year",
        "companies",
        "master_id",
        "formats",
    ):
        del cached[field]

    release = from_cached(cached)

    assert (release.genres, release.year, release.companies) == ((), None, ())


def test_the_journal_codec_round_trips_what_a_journal_records() -> None:
    release = _release_with_every_field()

    read_release = release_of(as_entry(release))

    assert (read_release.discogs_id, read_release.title, read_release.artist) == (
        123456,
        release.title,
        release.artist,
    )
    assert [
        (track.position, track.title, track.duration_ms)
        for track in read_release.tracks
    ] == [(track.position, track.title, track.duration_ms) for track in release.tracks]
    assert (read_release.genres, read_release.styles, read_release.rating) == (
        ("Rock",),
        ("Prog Rock",),
        5,
    )


def test_the_cache_document_is_written_as_it_always_was() -> None:
    assert json.dumps(as_cached(_release_with_every_field())) == json.dumps(CACHED)


def test_the_cache_document_on_disk_reads_and_rewrites_the_same() -> None:
    assert as_cached(from_cached(json.loads(json.dumps(CACHED)))) == CACHED


CACHED: dict[str, Any] = {
    "discogs_id": 123456,
    "title": "The Dark Side of the Moon",
    "artist": "Pink Floyd",
    "tracks": [
        {
            "position": "A1",
            "title": "Speak to Me",
            "duration_ms": 67000,
            "artists": ["Nick Mason"],
            "personnel": [{"name": "Nick Mason", "role": "Tape", "uncredited": True}],
            "index": 1,
            "side": "A",
        },
        {
            "position": "B1",
            "title": "Money",
            "duration_ms": 382000,
            "artists": [],
            "personnel": [],
            "index": 2,
            "side": "B",
        },
    ],
    "cover_image": "https://example.invalid/cover.jpg",
    "genres": ["Rock"],
    "styles": ["Prog Rock"],
    "date_added": "2025-12-31T17:54:39+00:00",
    "rating": 5,
    "year": 2016,
    "original_year": 1973,
    "companies": [{"discogs_id": 7, "name": "EMI", "role": "Pressed By"}],
    "master_id": 10362,
    "formats": [{"sides": 2, "diameter_in": 12, "rpm": 33.333333333333336}],
}
"""Both documents as they were first written, key order included, so a cache or a
journal already on disk still reads and re-serializes the same."""


def test_the_journal_entry_is_written_as_it_always_was() -> None:
    entry = as_entry(_release_with_every_field())

    assert json.dumps(asdict(entry)) == json.dumps(ENTRY)
    assert entry.genres == ("Rock",)


def test_the_journal_entry_on_disk_reads_and_rewrites_the_same() -> None:
    read = release_of(CollectionRelease(**json.loads(json.dumps(ENTRY))))

    rewritten = asdict(as_entry(read))

    assert json.dumps(rewritten) == json.dumps(ENTRY)


ENTRY: dict[str, Any] = {
    "discogs_id": 123456,
    "artist": "Pink Floyd",
    "title": "The Dark Side of the Moon",
    "tracklist": [
        {
            "position": "A1",
            "side": "A",
            "index": 1,
            "title": "Speak to Me",
            "duration_ms": 67000,
            "artists": ["Nick Mason"],
        },
        {
            "position": "B1",
            "side": "B",
            "index": 2,
            "title": "Money",
            "duration_ms": 382000,
            "artists": [],
        },
    ],
    "cover_image": "https://example.invalid/cover.jpg",
    "genres": ["Rock"],
    "styles": ["Prog Rock"],
    "date_added": "2025-12-31T17:54:39+00:00",
    "rating": 5,
}


def test_a_release_read_from_a_journal_has_only_what_the_journal_holds() -> None:
    release = _release_with_every_field()

    read = release_of(as_entry(release))

    assert read.tracks[0].personnel == ()
    assert (read.year, read.companies) == (None, ())
    assert read.added_at == release.added_at


def test_the_journal_codec_round_trips_what_was_learned_about_a_work() -> None:
    release = _release_with_every_field()
    facts = WorkFacts(unambiguous=True, names=(WorkName("Uno", unambiguous=False),))
    learned = replace(
        release, tracks=(replace(release.tracks[0], work=facts), *release.tracks[1:])
    )

    entry = as_entry(learned)
    read = release_of(entry)

    assert entry.tracklist[0]["work"] == {
        "unambiguous": True,
        "names": [{"name": "Uno", "unambiguous": False}],
    }
    assert "work" not in entry.tracklist[1]
    assert read.tracks[0].work == facts
    assert read.tracks[1].work is None


def test_the_journal_codec_marks_a_learned_duration() -> None:
    release = _release_with_every_field()
    lent = replace(release.tracks[0], duration_learned=True)
    learned = replace(release, tracks=(lent, *release.tracks[1:]))

    entry = as_entry(learned)
    read = release_of(entry)

    assert entry.tracklist[0]["duration_learned"] is True
    assert "duration_learned" not in entry.tracklist[1]
    assert read.tracks[0].duration_learned
    assert not read.tracks[1].duration_learned


def _release_with_every_field() -> Release:
    return Release(
        discogs_id=123456,
        title="The Dark Side of the Moon",
        artist="Pink Floyd",
        tracks=(
            Track(
                position="A1",
                title="Speak to Me",
                duration_ms=67000,
                artists=("Nick Mason",),
                personnel=(Personnel(name="Nick Mason", role="Tape", uncredited=True),),
            ),
            Track(position="B1", title="Money", duration_ms=382000),
        ),
        cover_image="https://example.invalid/cover.jpg",
        genres=("Rock",),
        styles=("Prog Rock",),
        date_added="2025-12-31T17:54:39+00:00",
        rating=5,
        year=2016,
        original_year=1973,
        companies=(Company(discogs_id=7, name="EMI", role="Pressed By"),),
        master_id=10362,
        formats=(VinylFormat(sides=2, diameter_in=12, rpm=100 / 3),),
    )
