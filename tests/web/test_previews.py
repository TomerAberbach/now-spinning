import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2
from PIL import Image

from now_spinning.collection.cache import JsonReleaseCache, release_cache_path
from now_spinning.collection.places import place_cache_path
from now_spinning.collection.release import Company, Release
from now_spinning.collection.source import AsPublished
from now_spinning.history.lines import write_listen, write_playback
from tests.fakes import history_listen, history_playback
from tests.web.clients import client_of


async def test_a_preview_is_drawn_at_the_panels_size(tmp_path: Path) -> None:
    play_a_record(tmp_path)

    response = await preview_of(tmp_path, "distance")

    assert response.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (960, 680)


async def test_a_preview_is_turned_with_the_panel(tmp_path: Path) -> None:
    play_a_record(tmp_path)

    response = await preview_of(tmp_path, "distance", rotate=90)

    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (680, 960)


async def test_a_preview_says_whether_the_rotation_passes_the_screen_over(
    tmp_path: Path,
) -> None:
    play_a_record(tmp_path)

    sparse = [
        (await preview_of(tmp_path, slot)).headers["x-sparse"]
        for slot in ("distance", "listening")
    ]

    assert sparse == ["false", "true"]


async def test_there_is_no_preview_of_a_screen_with_nothing_to_show(
    tmp_path: Path,
) -> None:
    response = await preview_of(tmp_path, "trace")

    assert response.status_code == 404


async def test_there_is_no_preview_of_an_unknown_screen(tmp_path: Path) -> None:
    response = await preview_of(tmp_path, "card")

    assert response.status_code == 404


async def test_a_preview_places_companies_from_the_cache_and_looks_none_up(
    tmp_path: Path,
) -> None:
    play_a_record(tmp_path)
    places = place_cache_path(tmp_path)
    places.write_text(
        json.dumps({"7": {"latitude": 40.7, "longitude": -74.0}}), encoding="utf-8"
    )
    before = places.read_bytes()

    response = await preview_of(tmp_path, "origins")

    assert response.status_code == 200
    assert places.read_bytes() == before


def play_a_record(directory: Path) -> None:
    release = Release(
        discogs_id=1,
        title="Kind of Blue",
        artist="Miles Davis",
        companies=(
            Company(7, "30th Street Studio", "Recorded At"),
            Company(8, "An Unplaced Plant", "Pressed By"),
        ),
    )
    JsonReleaseCache(release_cache_path(directory), []).save(AsPublished([release]))
    began = datetime.now(UTC) - timedelta(hours=1)
    ended = began + timedelta(minutes=20)
    history = directory / "history"
    write_listen(history, history_listen(release.info(), began, ended))
    write_playback(history, history_playback(release.info(), began, ended))


async def preview_of(directory: Path, slot: str, *, rotate: int = 0) -> httpx2.Response:
    async with client_of(
        cache_dir=directory,
        history={"enabled": True, "dir": directory / "history"},
        eink={"rotate": rotate},
    ) as http:
        return await http.get(f"/api/panel/previews/{slot}")
