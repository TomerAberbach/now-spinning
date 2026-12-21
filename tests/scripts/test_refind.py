import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.release import Release, Track
from now_spinning.collection.work import WorkFacts, WorkName
from now_spinning.collection.works import WorkCache, work_cache_path
from tests.collection.fakes import fetched
from tests.paths import REPO_ROOT


@pytest.mark.parametrize(
    ("enabled", "judged"),
    [("true", "ACCEPTED"), ("false", "no reading that could stand")],
)
def test_works_are_found_by_only_where_musicbrainz_is_on(
    tmp_path: Path, enabled: str, judged: str
) -> None:
    release = Release(
        discogs_id=1,
        title="Nausicaa Symphony",
        artist="Joe Hisaishi",
        tracks=(Track(position="A1", title="Nausicaa", duration_ms=200_000),),
    )
    JsonReleaseCache(release_cache_path(tmp_path / "cache"), []).save(fetched(release))
    WorkCache(work_cache_path(tmp_path / "cache")).record(
        "Joe Hisaishi",
        "Nausicaa",
        WorkFacts(names=(WorkName("The Valley of the Wind", unambiguous=True),)),
        at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    (tmp_path / "config.toml").write_text(f"[musicbrainz]\nenabled = {enabled}\n")
    (tmp_path / "journal.jsonl").write_text(
        json.dumps(identify_returned("The Valley of the Wind", "Joe Hisaishi"))
    )

    refound = subprocess.run(
        [
            sys.executable,
            REPO_ROOT / "scripts" / "debug" / "refind.py",
            tmp_path / "journal.jsonl",
            "--config",
            tmp_path / "config.toml",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert judged in refound.stdout


def identify_returned(title: str, artist: str) -> dict[str, Any]:
    return {
        "kind": "identify.returned",
        "seq": 1,
        "t": 1.0,
        "recognized": True,
        "latency_ms": 1,
        "raw": {
            "status": {"code": 0, "msg": "Success"},
            "metadata": {
                "music": [
                    {
                        "title": title,
                        "artists": [{"name": artist}],
                        "score": 100,
                        "duration_ms": 200_000,
                        "play_offset_ms": 10_000,
                    }
                ]
            },
        },
    }


def test_an_answer_no_release_could_stand_for_is_held(tmp_path: Path) -> None:
    JsonReleaseCache(release_cache_path(tmp_path / "cache"), []).save(fetched())
    (tmp_path / "config.toml").write_text("[musicbrainz]\nenabled = false\n")
    (tmp_path / "journal.jsonl").write_text(
        json.dumps(identify_returned("Colorful Midst", "The Main Squeeze"))
    )

    refound = subprocess.run(
        [
            sys.executable,
            REPO_ROOT / "scripts" / "debug" / "refind.py",
            tmp_path / "journal.jsonl",
            "--config",
            tmp_path / "config.toml",
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "HELD" in refound.stdout
