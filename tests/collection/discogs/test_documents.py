from typing import Any

import pytest

from now_spinning.collection.discogs.documents import normalize_release
from now_spinning.collection.release import Release
from tests.collection.discogs.fakes import (
    FakeDiscogs,
    fetch_all,
    listing_entry,
    release_document,
)


@pytest.mark.parametrize(
    "listed,artist",
    [
        ("Couch (15)", "Couch"),
        ("Sunny Day (Real Estate)", "Sunny Day (Real Estate)"),
    ],
    ids=["numbered", "parenthetical"],
)
async def test_the_artist_is_taken_from_the_document_without_its_suffix(
    listed: str, artist: str
) -> None:
    document = release_document(1, "AlbumSession") | {"artists": [{"name": listed}]}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    releases = await fetch_all(discogs)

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
    document = release_document(1, "AlbumSession") | filing
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert release.genres == genres
    assert release.styles == styles


async def test_when_a_record_was_shelved_comes_from_the_listing_in_utc() -> None:
    listing_document = listing_entry(1) | {"date_added": "2025-12-31T09:54:39-08:00"}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_document]},
        releases={1: release_document(1, "AlbumSession")},
    )

    (release,) = await fetch_all(discogs)

    assert release.date_added == "2025-12-31T17:54:39+00:00"


@pytest.mark.parametrize(
    ("listed", "rating"),
    [(4, 4), (0, None), ("great", None)],
    ids=["rated", "unrated", "unreadable"],
)
async def test_an_unrated_record_is_rated_nothing_rather_than_zero(
    listed: Any, rating: int | None
) -> None:
    listing_document = listing_entry(1) | {"rating": listed}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_document]},
        releases={1: release_document(1, "AlbumSession")},
    )

    (release,) = await fetch_all(discogs)

    assert release.rating == rating


async def test_a_cd_pressing_of_the_same_album_is_left_out_unfetched() -> None:
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1), listing_entry(2, format_name="CD")]},
        releases={
            1: release_document(1, "Vinyl one"),
            2: release_document(2, "The CD"),
        },
    )

    releases = await fetch_all(discogs)

    assert [release.title for release in releases] == ["Vinyl one"]
    assert discogs.releases_fetched == [1]


async def test_the_year_a_pressing_was_made_comes_back_with_it() -> None:
    document = release_document(1, "AlbumSession") | {"year": 1978, "country": "US"}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert (release.year, release.country) == (1978, "US")


async def test_a_reissue_carries_the_year_the_recording_came_out() -> None:
    document = release_document(1, "AlbumSession") | {"year": 2023, "master_id": 55}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1956}},
    )

    (release,) = await fetch_all(discogs)

    assert (release.original_year, release.year) == (1956, 2023)


async def test_an_original_pressing_carries_no_second_year() -> None:
    document = release_document(1, "AlbumSession") | {"year": 1977, "master_id": 55}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1977}},
    )

    (release,) = await fetch_all(discogs)

    assert release.original_year is None


async def test_a_release_belonging_to_no_master_is_not_asked_about_one() -> None:
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: release_document(1, "AlbumSession")},
    )

    (release,) = await fetch_all(discogs)

    assert release.original_year is None
    assert not [path for path in discogs.paths if path.startswith("/masters/")]


async def test_the_plant_and_the_studio_come_back_with_the_record() -> None:
    document = release_document(1, "AlbumSession") | {
        "companies": [
            {
                "id": 7,
                "name": "United Record Pressing",
                "entity_type_name": "Pressed By",
            },
            {"id": 9, "name": "Sound City", "entity_type_name": "Recorded At"},
        ]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [company.name for company in release.made_by("Pressed By")] == [
        "United Record Pressing"
    ]
    assert [company.name for company in release.made_by("Recorded At")] == [
        "Sound City"
    ]


async def test_someone_credited_for_several_things_is_credited_once_each() -> None:
    document = release_document(1, "AlbumSession") | {
        "extraartists": [{"name": "Paul McCartney", "role": "Bass, Vocals"}]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [(credit.name, credit.role) for credit in release.credits] == [
        ("Paul McCartney", "Bass"),
        ("Paul McCartney", "Vocals"),
    ]


async def test_a_player_the_sleeve_does_not_name_is_marked_as_uncredited() -> None:
    document = release_document(1, "AlbumSession") | {
        "extraartists": [{"name": "George Martin", "role": "Organ [Uncredited]"}]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [(credit.role, credit.uncredited) for credit in release.credits] == [
        ("Organ", True)
    ]


async def test_a_track_carries_the_people_credited_on_it_alone() -> None:
    document = release_document(1, "AlbumSession") | {
        "tracklist": [
            {
                "position": "A1",
                "title": "One",
                "duration": "3:20",
                "extraartists": [{"name": "Billy Preston", "role": "Organ"}],
            }
        ]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [(credit.name, credit.role) for credit in release.tracks[0].credits] == [
        ("Billy Preston", "Organ")
    ]


async def test_a_comma_inside_a_roles_qualifier_does_not_split_it() -> None:
    document = release_document(1, "AlbumSession") | {
        "extraartists": [
            {"name": "George Harrison", "role": "Guitar [Acoustic, Electric], Vocals"}
        ]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [credit.role for credit in release.credits] == ["Guitar", "Vocals"]


async def test_a_credited_name_loses_its_same_name_suffix_like_an_artist() -> None:
    document = release_document(1, "AlbumSession") | {
        "extraartists": [{"name": "Mick Jones (2)", "role": "Guitar"}]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [credit.name for credit in release.credits] == ["Mick Jones"]


def release_with_tracklist(tracklist: list[dict[str, Any]]) -> Release:
    document = release_document(1, "AlbumSession") | {"tracklist": tracklist}
    return normalize_release(document, listing_entry(1))


@pytest.mark.parametrize(
    ("duration", "duration_ms"),
    [
        ("3:45", 225_000),
        ("0:30", 30_000),
        ("12:05", 725_000),
        ("1:02:33", (3600 + 120 + 33) * 1000),
        ("", None),
        ("unknown", None),
    ],
    ids=["mm:ss", "m:ss", "mm:ss-long", "h:mm:ss", "blank", "unparseable"],
)
def test_a_duration_is_read_off_the_entry_where_it_parses(
    duration: str, duration_ms: int | None
) -> None:
    release = release_with_tracklist(
        [{"position": "A1", "title": "One", "duration": duration}]
    )

    assert release.tracks[0].duration_ms == duration_ms


def test_a_tracklist_keeps_its_tracks_and_drops_its_headings() -> None:
    release = release_with_tracklist(
        [
            {"position": "A1", "title": "Opener", "duration": "3:45"},
            {"position": "", "title": "Side A heading", "duration": ""},
            {"position": "A2", "title": "Second", "duration": ""},
            {"position": "B1", "title": "Flip", "duration": "4:00"},
        ]
    )

    assert [(track.position, track.side, track.title) for track in release.tracks] == [
        ("A1", "A", "Opener"),
        ("A2", "A", "Second"),
        ("B1", "B", "Flip"),
    ]
    assert [track.index for track in release.tracks] == [1, 2, 3]


def test_a_work_listed_as_an_index_track_keeps_its_movements_as_tracks() -> None:
    release = release_with_tracklist(
        [
            {
                "position": "",
                "type_": "index",
                "title": "Symphony No. 5",
                "duration": "",
                "sub_tracks": [
                    {
                        "position": "A1",
                        "type_": "track",
                        "title": "I. Allegro Con Brio",
                        "duration": "7:20",
                    },
                    {
                        "position": "A2",
                        "type_": "track",
                        "title": "II. Andante Con Moto",
                        "duration": "9:50",
                    },
                ],
            },
            {"position": "", "type_": "heading", "title": "Side B", "duration": ""},
            {"position": "B1", "type_": "track", "title": "Egmont", "duration": ""},
        ]
    )

    assert [
        (track.position, track.side, track.title, track.duration_ms)
        for track in release.tracks
    ] == [
        ("A1", "A", "I. Allegro Con Brio", 440_000),
        ("A2", "A", "II. Andante Con Moto", 590_000),
        ("B1", "B", "Egmont", None),
    ]
    assert [track.index for track in release.tracks] == [1, 2, 3]


def test_an_index_track_with_a_position_and_no_movements_is_a_track() -> None:
    release = release_with_tracklist(
        [{"position": "A1", "type_": "index", "title": "Suite", "duration": "20:00"}]
    )

    assert [(track.position, track.title) for track in release.tracks] == [
        ("A1", "Suite")
    ]
