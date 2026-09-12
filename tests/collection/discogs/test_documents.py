"""What Discogs's documents mean, read through a fetch of them."""

from typing import Any

import pytest

from now_spinning.collection.discogs import build_tracks, parse_duration_ms
from now_spinning.collection.release import Release
from tests.collection.discogs.fakes import (
    FakeDiscogs,
    fetch_all,
    listing_entry,
    release_document,
)

# -- what Discogs's documents mean ---------------------------------------------


@pytest.mark.parametrize(
    "listed,artist",
    [
        # Discogs disambiguates a repeated name with a number, which is its
        # bookkeeping rather than part of the name.
        ("Couch (15)", "Couch"),
        ("Sunny Day (Real Estate)", "Sunny Day (Real Estate)"),
    ],
    ids=["numbered", "parenthetical"],
)
async def test_the_artist_is_taken_from_the_document_without_its_suffix(
    listed: str, artist: str
) -> None:
    document = release_document(1, "Album") | {"artists": [{"name": listed}]}
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    releases = await fetch_all(fake)

    assert [release.artist for release in releases] == [artist]


@pytest.mark.parametrize(
    ("filing", "genres", "styles"),
    [
        (
            {"genres": ["Rock"], "styles": ["Post-Punk", " New Wave "]},
            ("Rock",),
            ("Post-Punk", "New Wave"),
        ),
        ({}, (), ()),
    ],
    ids=["filed", "filed-under-nothing"],
)
async def test_how_discogs_files_the_record_comes_back_with_it(
    filing: dict[str, Any], genres: tuple[str, ...], styles: tuple[str, ...]
) -> None:
    """Discogs leaves both out on a release nobody has filed, which is
    common on classical pressings."""
    document = release_document(1, "Album") | filing
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert release.genres == genres
    assert release.styles == styles


async def test_when_a_record_was_shelved_comes_from_the_listing_in_utc() -> None:
    """Discogs answers in the offset its owner was in, and two of those sort
    by their digits rather than by their moments."""
    listed = listing_entry(1) | {"date_added": "2025-12-31T09:54:39-08:00"}
    fake = FakeDiscogs(
        collections={"tomer": [listed]}, releases={1: release_document(1, "Album")}
    )

    (release,) = await fetch_all(fake)

    assert release.date_added == "2025-12-31T17:54:39+00:00"


@pytest.mark.parametrize(
    ("listed", "rating"),
    [(4, 4), (0, None), ("great", None)],
    ids=["rated", "unrated", "unreadable"],
)
async def test_an_unrated_record_is_rated_nothing_rather_than_zero(
    listed: Any, rating: int | None
) -> None:
    """Zero is Discogs's answer for a record nobody rated, and it would rank
    below every real rating rather than beside them."""
    entry = listing_entry(1) | {"rating": listed}
    fake = FakeDiscogs(
        collections={"tomer": [entry]}, releases={1: release_document(1, "Album")}
    )

    (release,) = await fetch_all(fake)

    assert release.rating == rating


async def test_a_cd_pressing_of_the_same_album_is_left_out_unfetched() -> None:
    """A CD ties the fuzzy match, and its tracklist is sideless and often
    duration-less, so the timing model would lack what it depends on. The
    listing already says which format it is, so it costs no request."""
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(2, format_name="CD")]},
        releases={
            1: release_document(1, "Vinyl one"),
            2: release_document(2, "The CD"),
        },
    )

    releases = await fetch_all(fake)

    assert [release.title for release in releases] == ["Vinyl one"]
    assert fake.releases_fetched == [1]


# -- where and when a record was made ------------------------------------------


async def test_the_year_a_pressing_was_made_comes_back_with_it() -> None:
    document = release_document(1, "Album") | {"year": 1978, "country": "US"}
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert (release.year, release.country) == (1978, "US")


async def test_a_reissue_carries_the_year_the_recording_came_out() -> None:
    """`year` on a release is the pressing's. Half a shelf of reissues dates
    from the last ten years whatever is on them, so the master is asked."""
    document = release_document(1, "Album") | {"year": 2023, "master_id": 55}
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1956}},
    )

    (release,) = await fetch_all(fake)

    assert (release.original_year, release.year) == (1956, 2023)


async def test_an_original_pressing_carries_no_second_year() -> None:
    """A master dated the same year as the pressing in front of it says
    nothing the pressing year did not."""
    document = release_document(1, "Album") | {"year": 1977, "master_id": 55}
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1977}},
    )

    (release,) = await fetch_all(fake)

    assert release.original_year is None


async def test_a_release_belonging_to_no_master_is_not_asked_about_one() -> None:
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: release_document(1, "Album")},
    )

    (release,) = await fetch_all(fake)

    assert release.original_year is None
    assert not [path for path in fake.paths if path.startswith("/masters/")]


async def test_the_plant_and_the_studio_come_back_with_the_record() -> None:
    document = release_document(1, "Album") | {
        "companies": [
            {
                "id": 7,
                "name": "United Record Pressing",
                "entity_type_name": "Pressed By",
            },
            {"id": 9, "name": "Sound City", "entity_type_name": "Recorded At"},
        ]
    }
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert [c.name for c in release.made_by("Pressed By")] == ["United Record Pressing"]
    assert [c.name for c in release.made_by("Recorded At")] == ["Sound City"]


async def test_someone_credited_for_several_things_is_credited_once_each() -> None:
    """Discogs joins a person's roles with commas, and a question about who
    played bass should not have to scan a string for it."""
    document = release_document(1, "Album") | {
        "extraartists": [{"name": "Paul McCartney", "role": "Bass, Vocals"}]
    }
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert [(c.name, c.role) for c in release.credits] == [
        ("Paul McCartney", "Bass"),
        ("Paul McCartney", "Vocals"),
    ]


async def test_a_player_the_sleeve_does_not_name_is_marked_as_uncredited() -> None:
    document = release_document(1, "Album") | {
        "extraartists": [{"name": "George Martin", "role": "Organ [Uncredited]"}]
    }
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert [(c.role, c.uncredited) for c in release.credits] == [("Organ", True)]


async def test_a_track_carries_the_people_credited_on_it_alone() -> None:
    document = release_document(1, "Album") | {
        "tracklist": [
            {
                "position": "A1",
                "title": "One",
                "duration": "3:20",
                "extraartists": [{"name": "Billy Preston", "role": "Organ"}],
            }
        ]
    }
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert [(c.name, c.role) for c in release.tracks[0].credits] == [
        ("Billy Preston", "Organ")
    ]


async def test_a_credited_name_loses_its_same_name_suffix_like_an_artist() -> None:
    """It is Discogs bookkeeping, and a fact naming "Mick Jones (2)" puts it
    on a panel someone reads."""
    document = release_document(1, "Album") | {
        "extraartists": [{"name": "Mick Jones (2)", "role": "Guitar"}]
    }
    fake = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(fake)

    assert [c.name for c in release.credits] == ["Mick Jones"]


# -- tracklists ----------------------------------------------------------------


def test_parse_duration_mm_ss() -> None:
    assert parse_duration_ms("3:45") == 225000
    assert parse_duration_ms("0:30") == 30000
    assert parse_duration_ms("12:05") == 725000


def test_parse_duration_hh_mm_ss() -> None:
    assert parse_duration_ms("1:02:33") == (3600 + 120 + 33) * 1000


def test_parse_duration_blank_or_bad() -> None:
    assert parse_duration_ms("") is None
    assert parse_duration_ms(None) is None
    assert parse_duration_ms("unknown") is None


def test_build_tracks_reads_sides_and_durations_off_the_entries() -> None:
    raw = [
        {"position": "A1", "title": "Opener", "duration": "3:45"},
        {"position": "", "title": "Side A heading", "duration": ""},  # skipped
        {"position": "A2", "title": "Second", "duration": ""},
        {"position": "B1", "title": "Flip", "duration": "4:00"},
    ]
    tracks = build_tracks(raw)
    assert [t.position for t in tracks] == ["A1", "A2", "B1"]
    assert [t.side for t in tracks] == ["A", "A", "B"]
    assert tracks[0].duration_ms == 225000
    assert tracks[1].duration_ms is None
    assert tracks[2].duration_ms == 240000


def test_a_release_numbers_the_tracklist_it_is_built_from() -> None:
    """A track is numbered by the release it sits on, so a tracklist is
    numbered wherever it came from, hand-built examples included."""
    release = Release(
        discogs_id=1,
        artist="Artist",
        title="Album",
        tracks=build_tracks(
            [
                {"position": "A1", "title": "Opener", "duration": "3:45"},
                {"position": "A2", "title": "Second", "duration": ""},
                {"position": "B1", "title": "Flip", "duration": "4:00"},
            ]
        ),
    )

    assert [t.index for t in release.tracks] == [1, 2, 3]
