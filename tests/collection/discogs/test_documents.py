from typing import Any

import pytest

from now_spinning.collection.discogs.documents import (
    described_place,
    label_contact,
    normalize_release,
)
from now_spinning.collection.release import Release, VinylFormat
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
        ("Various", None),
        ("", None),
    ],
    ids=["numbered", "parenthetical", "compilation", "blank"],
)
async def test_the_artist_is_taken_from_the_document_without_its_suffix(
    listed: str, artist: str | None
) -> None:
    document = release_document(1, "Release") | {"artists": [{"name": listed}]}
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
async def test_how_discogs_files_the_release_comes_back_with_it(
    filing: dict[str, Any], genres: tuple[str, ...], styles: tuple[str, ...]
) -> None:
    document = release_document(1, "Release") | filing
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert release.genres == genres
    assert release.styles == styles


async def test_when_a_release_was_added_comes_from_the_listing_in_utc() -> None:
    listing_document = listing_entry(1) | {"date_added": "2025-12-31T09:54:39-08:00"}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_document]},
        releases={1: release_document(1, "Release")},
    )

    (release,) = await fetch_all(discogs)

    assert release.date_added == "2025-12-31T17:54:39+00:00"


@pytest.mark.parametrize(
    ("listed", "rating"),
    [(4, 4), (0, None), ("great", None)],
    ids=["rated", "unrated", "unreadable"],
)
async def test_an_unrated_release_is_rated_nothing_rather_than_zero(
    listed: Any, rating: int | None
) -> None:
    listing_document = listing_entry(1) | {"rating": listed}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_document]},
        releases={1: release_document(1, "Release")},
    )

    (release,) = await fetch_all(discogs)

    assert release.rating == rating


async def test_a_cd_pressing_is_left_out_unfetched() -> None:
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
    document = release_document(1, "Release") | {"year": 1978}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert release.year == 1978


def test_each_vinyl_format_counts_its_sides_and_keeps_what_it_lists() -> None:
    document = release_document(1, "Breakfast") | {
        "formats": [
            {"name": "Vinyl", "qty": "1", "descriptions": ["LP", "Stereo"]},
            {"name": "Vinyl", "qty": "2", "descriptions": ['7"', "45 RPM"]},
            {"name": "Vinyl", "qty": "1", "descriptions": ['10"', "33 ⅓ RPM"]},
            {"name": "Vinyl", "qty": "1", "descriptions": ["LP", "Single Sided"]},
            {"name": "All Media", "qty": "1", "descriptions": ["Album"]},
        ]
    }

    release = normalize_release(document, {}, None)

    assert release.formats == (
        VinylFormat(sides=2),
        VinylFormat(sides=4, diameter_in=7, rpm=45),
        VinylFormat(sides=2, diameter_in=10, rpm=100 / 3),
        VinylFormat(sides=1),
    )


async def test_a_reissue_carries_the_year_the_recording_came_out() -> None:
    document = release_document(1, "Release") | {"year": 2023, "master_id": 55}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1956}},
    )

    (release,) = await fetch_all(discogs)

    assert (release.original_year, release.year) == (1956, 2023)
    assert release.master_id == 55


async def test_an_original_pressing_is_dated_by_its_master() -> None:
    document = release_document(1, "Release") | {"year": 1977, "master_id": 55}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: document},
        masters={55: {"id": 55, "year": 1977}},
    )

    (release,) = await fetch_all(discogs)

    assert release.original_year == 1977


async def test_a_release_belonging_to_no_master_is_its_own_original() -> None:
    document = release_document(1, "Release") | {"year": 1977}
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert release.original_year == 1977


async def test_a_release_belonging_to_no_master_is_not_asked_about_one() -> None:
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]},
        releases={1: release_document(1, "Release")},
    )

    (release,) = await fetch_all(discogs)

    assert release.original_year is None
    assert not [path for path in discogs.paths if path.startswith("/masters/")]


async def test_the_plant_and_the_studio_come_back_with_the_release() -> None:
    document = release_document(1, "Release") | {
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


async def test_a_company_comes_back_without_the_number_discogs_tells_it_apart_by() -> (
    None
):
    document = release_document(1, "Release") | {
        "companies": [
            {"id": 9, "name": "Sound City (2)", "entity_type_name": "Recorded At"}
        ]
    }
    discogs = FakeDiscogs(
        collections={"tomer": [listing_entry(1)]}, releases={1: document}
    )

    (release,) = await fetch_all(discogs)

    assert [company.name for company in release.made_by("Recorded At")] == [
        "Sound City"
    ]


def test_someone_credited_for_several_things_is_credited_once_each() -> None:
    release = release_with_personnel(
        [{"name": "Paul McCartney", "role": "Bass, Vocals"}]
    )

    assert [(person.name, person.role) for person in release.tracks[0].personnel] == [
        ("Paul McCartney", "Bass"),
        ("Paul McCartney", "Vocals"),
    ]


def test_a_player_the_sleeve_does_not_name_is_marked_as_uncredited() -> None:
    release = release_with_personnel(
        [{"name": "George Martin", "role": "Organ [Uncredited]"}]
    )

    assert [
        (person.role, person.uncredited) for person in release.tracks[0].personnel
    ] == [("Organ", True)]


def test_a_track_carries_the_people_credited_on_it_alone() -> None:
    release = release_with_tracklist(
        [
            {
                "position": "A1",
                "title": "One",
                "duration": "3:20",
                "extraartists": [{"name": "Billy Preston", "role": "Organ"}],
            },
            {"position": "A2", "title": "Two", "duration": "3:20"},
        ]
    )

    assert [(person.name, person.role) for person in release.tracks[0].personnel] == [
        ("Billy Preston", "Organ")
    ]
    assert release.tracks[1].personnel == ()


def test_a_comma_inside_a_roles_qualifier_does_not_split_it() -> None:
    release = release_with_personnel(
        [{"name": "George Harrison", "role": "Guitar [Acoustic, Electric], Vocals"}]
    )

    assert [person.role for person in release.tracks[0].personnel] == [
        "Guitar",
        "Vocals",
    ]


def test_a_credited_name_loses_its_same_name_suffix_like_an_artist() -> None:
    release = release_with_personnel([{"name": "Mick Jones (2)", "role": "Guitar"}])

    assert [person.name for person in release.tracks[0].personnel] == ["Mick Jones"]


def release_with_personnel(extraartists: list[dict[str, Any]]) -> Release:
    return release_with_tracklist(
        [{"position": "A1", "title": "One", "extraartists": extraartists}]
    )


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


def release_with_tracklist(tracklist: list[dict[str, Any]]) -> Release:
    document = release_document(1, "Release") | {"tracklist": tracklist}
    return normalize_release(document, listing_entry(1), None)


@pytest.mark.parametrize(
    "profile,place",
    [
        (
            "The Village Vanguard is a jazz club located at 178 7th Avenue South "
            "in Greenwich Village, New York City. The club was opened at this "
            "location on February 22, 1935, by [A=Max Gordon] (1903-1989).",
            "178 7th Avenue South, Greenwich Village, New York City",
        ),
        (
            "Studio located in Nederland, Colorado, USA.\r\n\r\nCaribou Ranch "
            "was a recording studio built by producer [a=James William Guercio] "
            "in 1972 in a converted barn.",
            "Nederland, Colorado, USA",
        ),
        (
            "Recording studio owned and run by [a966295], located in Morningside, "
            "a suburb in Auckland, New Zealand.",
            "Morningside, Auckland, New Zealand",
        ),
        (
            "The Bunker, Brooklyn (aka [l=The Bunker Studio]) is a recording "
            "studio in Williamsburg, Brooklyn NYC that is owned and operated by "
            "musician/engineers [a=John Davis (6)].",
            "Williamsburg, Brooklyn NYC",
        ),
        (
            "A studio located in St. Louis, Missouri. It opened in 1970.",
            "St. Louis, Missouri",
        ),
        (
            "Recording studios in Valley Village, California, USA.",
            "Valley Village, California, USA",
        ),
    ],
    ids=[
        "a street",
        "a town",
        "a suburb described",
        "a clause after",
        "an abbreviation",
        "plural",
    ],
)
def test_a_description_says_where_the_company_is(profile: str, place: str) -> None:
    assert described_place(profile) == place


@pytest.mark.parametrize(
    "profile",
    [
        "Capitol Records Distribution Corporation announced in 1968 the purchase "
        "of land in Winchester, Virginia for a new record and tape production "
        "plant.",
        "A studio favoured by Chicago blues players.",
        "Recorded in the studio in the 1970s.",
        "",
    ],
    ids=["a history", "a genre", "no place after the phrase", "empty"],
)
def test_a_description_that_does_not_say_where_the_company_is_names_nothing(
    profile: str,
) -> None:
    assert described_place(profile) is None


def test_the_description_follows_the_contact_as_a_block_of_its_own() -> None:
    contact = label_contact(
        {
            "contact_info": "info@figure8recording.com",
            "profile": "Recording studio in Prospect Heights, Brooklyn, USA.",
        }
    )

    assert contact == ("info@figure8recording.com\n\nProspect Heights, Brooklyn, USA")
    assert label_contact({"contact_info": "", "profile": ""}) is None
