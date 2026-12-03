from pathlib import Path

import httpx2
import pytest

from now_spinning.audio.recorder import Recorder
from now_spinning.control import (
    ControlServer,
    PanelPicture,
    QueueReply,
    ScreenControl,
    ScreenReply,
)
from now_spinning.idle_slot import IdleSlot
from now_spinning.live_state import LiveObserver
from tests.fakes import no_renewals
from tests.web.clients import client_of


@pytest.fixture
def socket_path(short_tmp_path: Path) -> Path:
    return short_tmp_path / "control.sock"


async def test_the_picture_is_the_panels_own(socket_path: Path) -> None:
    async with listening(socket_path, PaintedPanel(b"a png")):
        response = await picture_from(socket_path)

    assert response.headers["content-type"] == "image/png"
    assert response.content == b"a png"


async def test_the_picture_is_cached_by_the_browser_alone(socket_path: Path) -> None:
    async with listening(socket_path, PaintedPanel(b"a png")):
        response = await picture_from(socket_path)

    assert response.headers["cache-control"].startswith("private, max-age=")


async def test_there_is_no_picture_of_a_panel_yet_to_be_painted(
    socket_path: Path,
) -> None:
    async with listening(socket_path, PaintedPanel(None)):
        response = await picture_from(socket_path)

    assert response.status_code == 404


async def test_there_is_no_picture_where_the_panel_is_off(socket_path: Path) -> None:
    async with listening(socket_path, None):
        response = await picture_from(socket_path)

    assert response.status_code == 409


async def test_the_picture_is_unavailable_with_no_process_listening(
    socket_path: Path,
) -> None:
    response = await picture_from(socket_path)

    assert response.status_code == 503


class PaintedPanel(ScreenControl):
    def __init__(self, png: bytes | None):
        self._png = png

    async def next_screen(self) -> ScreenReply:
        raise NotImplementedError

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        raise NotImplementedError

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        raise NotImplementedError

    def unqueue_screen(self) -> QueueReply:
        raise NotImplementedError

    async def picture(self) -> PanelPicture:
        return PanelPicture(self._png)


def listening(socket_path: Path, screens: ScreenControl | None) -> ControlServer:
    return ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals(), screens=screens
    )


async def picture_from(socket_path: Path) -> httpx2.Response:
    async with client_of(control_socket=socket_path) as http:
        return await http.get("/api/panel/picture")
