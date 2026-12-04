import subprocess
import sys
from pathlib import Path

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.places import PlaceCache, place_cache_path
from now_spinning.collection.release import Company, Release, Track
from now_spinning.place import Place
from tests.collection.fakes import fetched
from tests.paths import REPO_ROOT


def test_rates_count_a_distance_for_a_company_already_placed(tmp_path: Path) -> None:
    release = Release(
        discogs_id=1,
        title="Kind of Blue",
        artist="Miles Davis",
        tracks=(Track(position="A1", title="So What", duration_ms=562_000),),
        companies=(Company(7, "Record Industry", "Pressed By"),),
    )
    JsonReleaseCache(release_cache_path(tmp_path / "cache"), []).save(fetched(release))
    PlaceCache(place_cache_path(tmp_path / "cache")).remember(
        {7: Place(latitude=52.3874, longitude=4.6462)}
    )
    (tmp_path / "config.toml").write_text(
        "[home]\nlatitude = 52.3676\nlongitude = 4.9041\n"
    )

    printed = subprocess.run(
        [
            sys.executable,
            REPO_ROOT / "scripts" / "debug" / "facts.py",
            "--rates",
            "--config",
            tmp_path / "config.toml",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert fired_by_shape(printed)["plant_distance"] == "1/1"


def fired_by_shape(printed: str) -> dict[str, str]:
    return {
        columns[0]: columns[1]
        for line in printed.splitlines()
        if len(columns := line.split()) > 1
    }
