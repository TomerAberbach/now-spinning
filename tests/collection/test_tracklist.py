from now_spinning.collection.release import Release, parse_side
from now_spinning.collection.tracklist import build_tracks, parse_duration_ms


def test_parse_side_letter_positions() -> None:
    assert parse_side("A1") == "A"
    assert parse_side("B2") == "B"
    assert parse_side("C3") == "C"
    assert parse_side("b12") == "B"


def test_parse_side_missing() -> None:
    assert parse_side("1") == ""
    assert parse_side("") == ""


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
