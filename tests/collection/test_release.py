from dataclasses import fields

from now_spinning.collection.release import (
    Company,
    Credit,
    Release,
    Track,
    as_cached,
    as_entry,
    from_cached,
    from_entry,
    parse_side,
)


def test_parse_side_letter_positions() -> None:
    assert parse_side("A1") == "A"
    assert parse_side("B2") == "B"
    assert parse_side("C3") == "C"
    assert parse_side("b12") == "B"


def test_parse_side_missing() -> None:
    assert parse_side("1") == ""
    assert parse_side("") == ""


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
                credits=(Credit(name="Nick Mason", role="Tape", uncredited=True),),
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
        country="UK",
        companies=(Company(discogs_id=7, name="EMI", role="Pressed By"),),
        credits=(Credit(name="Alan Parsons", role="Engineer"),),
    )


def test_the_cache_codec_round_trips_every_field() -> None:
    release = _release_with_every_field()
    cached = as_cached(release)

    assert set(cached) == {dataclass_field.name for dataclass_field in fields(Release)}
    assert from_cached(cached) == release


def test_a_cache_entry_from_before_a_field_existed_still_reads() -> None:
    cached = as_cached(_release_with_every_field())
    for field in ("genres", "styles", "year", "original_year", "companies"):
        del cached[field]

    release = from_cached(cached)

    assert (release.genres, release.year, release.companies) == ((), None, ())


def test_the_journal_codec_round_trips_what_a_journal_records() -> None:
    release = _release_with_every_field()

    read_release = from_entry(as_entry(release))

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
