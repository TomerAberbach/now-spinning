import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.history import ToldFacts, read
from now_spinning.history.lines import (
    correct_listen,
    write_fact,
    write_listen,
    write_playback,
    write_suggestion,
)
from now_spinning.history.listens import Identity, Listen, Playback
from now_spinning.playback import Fact, ReleaseInfo, TrackInfo


def test_a_correction_finds_a_line_an_earlier_one_failed_to_rewrite(
    tmp_path: Path,
) -> None:
    write_listen(tmp_path, LISTEN)
    unwritten = replace(LISTEN, identity=identity("Exit"), corrected=True)

    path, found = correct_listen(
        tmp_path, unwritten, replace(LISTEN, identity=identity("Eden"), corrected=True)
    )

    (text,) = path.read_text(encoding="utf-8").splitlines()
    assert found is True
    assert json.loads(text)["track"]["title"] == "Eden"


def test_a_correction_with_no_line_to_rewrite_finds_none(tmp_path: Path) -> None:
    _, found = correct_listen(
        tmp_path, LISTEN, replace(LISTEN, identity=identity("Eden"))
    )

    assert found is False


def identity(title: str) -> Identity:
    return Identity(
        release=ReleaseInfo(
            discogs_id=12345, artist="Artist", title="Record", cover_image=None
        ),
        track=TrackInfo(
            side="A", position="A1", index=0, title=title, duration_ms=240_000
        ),
        fingerprint=True,
        title_similarity=None,
    )


LISTEN_AT = datetime(2026, 8, 8, 20, 14, tzinfo=UTC)
LISTEN = Listen(
    started_at=LISTEN_AT,
    ended_at=LISTEN_AT + timedelta(minutes=4),
    identity=None,
    corrected=False,
    ended_side=False,
)


def test_a_shape_told_about_a_record_is_read_back_against_that_record(
    tmp_path: Path,
) -> None:
    a_fact(tmp_path, release_id=1, shape="reprise_ahead")

    told_facts = _told_facts(tmp_path)

    assert told_facts.shape_told(1, "reprise_ahead") == AT
    assert told_facts.shape_told(2, "reprise_ahead") is None


def test_a_group_is_remembered_whatever_record_it_was_about(tmp_path: Path) -> None:
    a_fact(tmp_path, release_id=1, group="ahead")

    assert _told_facts(tmp_path).group_told("ahead") == AT


def test_the_latest_telling_is_the_one_remembered(tmp_path: Path) -> None:
    later = AT + timedelta(days=30)
    a_fact(tmp_path, at=AT)
    a_fact(tmp_path, at=later)

    assert _told_facts(tmp_path).shape_told(1, "reprise_ahead") == later


def test_a_history_holding_no_facts_remembers_none(tmp_path: Path) -> None:
    assert _told_facts(tmp_path).group_told("ahead") is None


def _told_facts(directory: Path) -> ToldFacts:
    return read(directory).told_facts


def test_a_fact_line_names_the_record_the_way_every_line_does(tmp_path: Path) -> None:
    a_fact(tmp_path, release_id=7)

    (line,) = [json.loads(text) for text in _lines(tmp_path)]

    assert line["release"] == {"discogs_id": 7, "artist": "Artist", "title": "Record 7"}


AT = datetime(2026, 8, 8, 21, 30, tzinfo=UTC)


def a_fact(
    directory: Path,
    *,
    release_id: int = 1,
    shape: str = "reprise_ahead",
    group: str = "ahead",
    at: datetime = AT,
) -> None:
    write_fact(
        directory,
        ReleaseInfo(
            discogs_id=release_id,
            artist="Artist",
            title=f"Record {release_id}",
            cover_image=None,
        ),
        Fact(text="a sentence", shape=shape, group=group),
        at,
    )


def _lines(directory: Path) -> list[str]:
    return [
        text
        for path in sorted(directory.glob("*.jsonl"))
        for text in path.read_text(encoding="utf-8").splitlines()
    ]


def test_each_kind_of_line_is_written_as_it_always_has_been(tmp_path: Path) -> None:
    listened = replace(LISTEN, identity=identity("Exit"))
    write_listen(tmp_path, listened)
    write_playback(
        tmp_path,
        Playback(
            started_at=LISTEN_AT,
            ended_at=LISTEN_AT + timedelta(minutes=20),
            identity=listened.identity,
            listens=5,
            ended_side=True,
        ),
    )
    a_fact(tmp_path)
    write_suggestion(
        tmp_path,
        ReleaseInfo(discogs_id=2, artist="Other", title="Next", cover_image=None),
        after_release=ReleaseInfo(
            discogs_id=1, artist="Artist", title="Record 1", cover_image=None
        ),
        at=AT,
    )

    assert _lines(tmp_path) == [
        WRITTEN_LISTEN,
        WRITTEN_PLAYBACK,
        WRITTEN_FACT,
        WRITTEN_SUGGESTION,
    ]


WRITTEN_LISTEN = (
    '{"v": 1, "kind": "listen", "started_at": "2026-08-08T20:14:00Z", '
    '"ended_at": "2026-08-08T20:18:00Z", '
    '"release": {"discogs_id": 12345, "artist": "Artist", "title": "Record"}, '
    '"track": {"side": "A", "position": "A1", "index": 0, "title": "Exit", '
    '"duration_ms": 240000}, "anchored_by": "fingerprint", '
    '"title_similarity": null, "corrected": false, "ended_side": false}'
)
WRITTEN_PLAYBACK = (
    '{"v": 1, "kind": "playback", "started_at": "2026-08-08T20:14:00Z", '
    '"ended_at": "2026-08-08T20:34:00Z", '
    '"release": {"discogs_id": 12345, "artist": "Artist", "title": "Record"}, '
    '"side": "A", "listens": 5, "ended_side": true}'
)
WRITTEN_FACT = (
    '{"v": 1, "kind": "fact", "started_at": "2026-08-08T21:30:00Z", '
    '"release": {"discogs_id": 1, "artist": "Artist", "title": "Record 1"}, '
    '"fact": {"text": "a sentence", "shape": "reprise_ahead", "group": "ahead"}}'
)
WRITTEN_SUGGESTION = (
    '{"v": 1, "kind": "suggestion", "started_at": "2026-08-08T21:30:00Z", '
    '"release": {"discogs_id": 2, "artist": "Other", "title": "Next"}, '
    '"after": {"discogs_id": 1, "artist": "Artist", "title": "Record 1"}}'
)
