import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.history.listens import Identity, Listen, correct, write
from now_spinning.playback import ReleaseInfo, TrackInfo


def test_a_correction_finds_a_line_an_earlier_one_failed_to_rewrite(
    tmp_path: Path,
) -> None:
    write(tmp_path, LISTEN)
    unwritten = replace(LISTEN, identity=identity("Exit"), corrected=True)

    path, found = correct(
        tmp_path, unwritten, replace(LISTEN, identity=identity("Eden"), corrected=True)
    )

    (text,) = path.read_text(encoding="utf-8").splitlines()
    assert found is True
    assert json.loads(text)["track"]["title"] == "Eden"


def test_a_correction_with_no_line_to_rewrite_finds_none(tmp_path: Path) -> None:
    _, found = correct(tmp_path, LISTEN, replace(LISTEN, identity=identity("Eden")))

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
        match_similarity=None,
    )


AT = datetime(2026, 8, 8, 20, 14, tzinfo=UTC)
LISTEN = Listen(
    started_at=AT,
    ended_at=AT + timedelta(minutes=4),
    identity=None,
    corrected=False,
    ended_side=False,
)
