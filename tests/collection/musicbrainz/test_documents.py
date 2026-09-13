from now_spinning.collection.musicbrainz.documents import (
    artists_query,
    parse_artist_names,
    parse_artist_search,
    parse_release_search,
    parse_release_tracks,
    parse_work_search,
    phrase,
    works_query,
)
from now_spinning.collection.work import FiledTrack, ReleaseListing, Work, WorkCredit
from tests.collection.musicbrainz.fakes import (
    artist_document,
    release_document,
    work_document,
)


def test_a_phrase_escapes_what_lucene_reads_as_syntax() -> None:
    assert phrase('Say "Hi" \\ Now') == '"Say \\"Hi\\" \\\\ Now"'


def test_a_work_is_searched_for_by_title_or_alias() -> None:
    assert works_query("Money") == 'work:"Money" OR alias:"Money"'


def test_a_work_document_becomes_its_names_and_its_writing_credits() -> None:
    count, works = parse_work_search(
        {
            "count": 1,
            "works": [
                work_document(
                    "w1",
                    "風の谷のナウシカ",
                    aliases=("Nausicaä of the Valley of the Wind",),
                    composer=("a1", "久石譲"),
                )
            ],
        }
    )

    assert count == 1
    assert works == (
        Work(
            work_id="w1",
            names=("風の谷のナウシカ", "Nausicaä of the Valley of the Wind"),
            credits=(WorkCredit(artist_id="a1", name="久石譲"),),
        ),
    )


def test_a_performance_relation_is_not_a_credit() -> None:
    _, works = parse_work_search({"count": 1, "works": [work_document("w1", "Money")]})

    assert works[0].credits == ()


def test_a_lyricist_and_a_writer_are_credits() -> None:
    _, works = parse_work_search(
        {
            "count": 2,
            "works": [
                work_document("w1", "Money", composer=("a1", "A"), role="lyricist"),
                work_document("w2", "Money", composer=("a2", "B"), role="writer"),
            ],
        }
    )

    assert [work.credits[0].name for work in works] == ["A", "B"]


def test_a_document_missing_its_id_is_left_out() -> None:
    _, works = parse_work_search({"count": 1, "works": [{"title": "Money"}]})

    assert works == ()


def test_an_artists_names_are_its_name_and_its_aliases_the_name_first() -> None:
    names = parse_artist_names(
        artist_document("a1", "久石譲", aliases=("Joe Hisaishi", "Hisaishi Joe"))
    )

    assert names == ("久石譲", "Joe Hisaishi", "Hisaishi Joe")


def test_a_release_listing_counts_its_tracks_across_media() -> None:
    document = {
        "id": "r1",
        "title": "Double",
        "media": [
            {"format": '12" Vinyl', "track-count": 5},
            {"format": '12" Vinyl', "track-count": 4},
        ],
    }

    [listing] = parse_release_search({"releases": [document]})

    assert listing == ReleaseListing(
        "r1", "Double", formats=('12" Vinyl', '12" Vinyl'), track_count=9
    )
    assert listing.on_vinyl


def test_a_releases_tracks_are_flattened_across_media_in_order() -> None:
    document = release_document("r1", "One", tracks=(("A1", 100), ("A2", None)))
    document["media"].append(
        {"format": "CD", "tracks": [{"title": "B1", "recording": {"length": 300}}]}
    )

    tracks = parse_release_tracks(document)

    assert tracks == (
        FiledTrack("A1", 100),
        FiledTrack("A2", None),
        FiledTrack("B1", 300),
    )


def test_an_artist_is_searched_for_by_name_or_alias() -> None:
    assert (
        artists_query("Joe Hisaishi") == 'artist:"Joe Hisaishi" OR alias:"Joe Hisaishi"'
    )


def test_an_artist_search_lists_each_artists_names_best_first() -> None:
    found = parse_artist_search(
        {
            "artists": [
                artist_document("a1", "久石譲", aliases=("Joe Hisaishi",)),
                artist_document("a2", "Joe Hisaishi Tribute Band"),
            ]
        }
    )

    assert found == (("久石譲", "Joe Hisaishi"), ("Joe Hisaishi Tribute Band",))
