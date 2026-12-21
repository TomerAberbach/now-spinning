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

    refound = refind(
        tmp_path, [identify_returned("The Valley of the Wind", "Joe Hisaishi")]
    )

    assert judged in refound


def test_an_answer_no_release_could_stand_for_is_held(tmp_path: Path) -> None:
    JsonReleaseCache(release_cache_path(tmp_path / "cache"), []).save(fetched())
    (tmp_path / "config.toml").write_text("[musicbrainz]\nenabled = false\n")

    refound = refind(
        tmp_path, [identify_returned("Colorful Midst", "The Main Squeeze")]
    )

    assert "HELD" in refound


BOUNDARY_PRESUMED = {"kind": "gap.arbitrating", "t": 96.0, "presumed_rest": False}
REST_PRESUMED = {"kind": "gap.arbitrating", "t": 96.0, "presumed_rest": True}
GAP_DROPPED = {"kind": "gap.dropped", "t": 97.0}


@pytest.mark.parametrize(
    ("held_gap", "position"),
    [
        ([BOUNDARY_PRESUMED], "A2"),
        ([REST_PRESUMED], "A1"),
        ([BOUNDARY_PRESUMED, GAP_DROPPED], "A1"),
        ([], "A1"),
    ],
)
def test_a_tie_goes_to_the_next_track_only_while_a_gap_is_presumed_a_boundary(
    tmp_path: Path, held_gap: list[dict[str, Any]], position: str
) -> None:
    JsonReleaseCache(release_cache_path(tmp_path / "cache"), []).save(
        fetched(INTERLUDE_THEN_SONG)
    )
    (tmp_path / "config.toml").write_text("[musicbrainz]\nenabled = false\n")

    refound = refind(
        tmp_path,
        [
            SEEDED_ON_THE_INTERLUDE,
            RESUMED_TO_ARBITRATE,
            *held_gap,
            identify_returned("Where Do We Go?", "The Main Squeeze"),
        ],
    )

    assert f"ACCEPTED  The Main Squeeze {position}" in refound


INTERLUDE_THEN_SONG = Release(
    discogs_id=1,
    title="The Main Squeeze",
    artist="The Main Squeeze",
    tracks=(
        Track(position="A1", title="Where Do We Go? (Interlude)", duration_ms=95_000),
        Track(position="A2", title="Where Do We Go?", duration_ms=260_000),
    ),
)
SEEDED_ON_THE_INTERLUDE = {
    "kind": "playhead.seeded",
    "t": 1.0,
    "release_id": 1,
    "position": "A1",
    "title": "Where Do We Go? (Interlude)",
    "started_t": 1.0,
    "duration_ms": 95_000,
    "duration_source": "fingerprint",
}
RESUMED_TO_ARBITRATE = {
    "kind": "playhead.resume",
    "t": 96.0,
    "gap": "undecided",
    "advanced": False,
    "ask": "arbitrate",
    "offset_ms": 95_000,
    "duration_ms": 95_000,
    "release_id": 1,
    "position": "A1",
}


def refind(tmp_path: Path, journal: list[dict[str, Any]]) -> str:
    """refind's output over ``journal``, with the config in ``tmp_path``."""
    (tmp_path / "journal.jsonl").write_text(
        "".join(
            json.dumps({"seq": seq, **entry}) + "\n"
            for seq, entry in enumerate(journal, start=1)
        )
    )
    return subprocess.run(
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
    ).stdout


def identify_returned(title: str, artist: str) -> dict[str, Any]:
    return {
        "kind": "identify.returned",
        "t": 100.0,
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
