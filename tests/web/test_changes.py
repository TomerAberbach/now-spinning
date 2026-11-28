import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest

from now_spinning.audio.recorder import Recorder
from now_spinning.control import (
    ControlServer,
    PanelPicture,
    QueueReply,
    ScreenControl,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from now_spinning.idle_slot import IdleSlot
from now_spinning.live_state import LiveObserver
from now_spinning.progress import Report
from now_spinning.renewal import Renewable, Renewals
from tests.web.clients import client_of


@pytest.fixture
def socket_path(short_tmp_path: Path) -> Path:
    return short_tmp_path / "control.sock"


@pytest.mark.parametrize(
    ("path", "change"),
    [
        ("/api/panel/next", "next screen"),
        ("/api/panel/show/genres", "set genres"),
        ("/api/panel/queue/origins", "queue origins"),
        ("/api/panel/unqueue", "unqueue"),
        ("/api/renewals/places", "renew places"),
    ],
)
async def test_a_change_is_taken_by_the_listening_process(
    socket_path: Path, path: str, change: str
) -> None:
    screens = ScriptedScreens()

    async with listening(socket_path, screens):
        response = await posted(socket_path, path)

    assert response.status_code == 204
    assert response.content == b""
    assert screens.changes == [change]


async def test_a_refused_change_is_answered_with_why(socket_path: Path) -> None:
    screens = ScriptedScreens(refusing="a record is playing")

    async with listening(socket_path, screens):
        response = await posted(socket_path, "/api/panel/show/genres")

    assert response.status_code == 409
    assert response.json() == {"detail": "a record is playing"}


async def test_a_renewal_cooling_off_is_refused(socket_path: Path) -> None:
    async with listening(socket_path, ScriptedScreens()):
        await posted(socket_path, "/api/renewals/places")
        response = await posted(socket_path, "/api/renewals/places")

    assert response.status_code == 409


@pytest.mark.parametrize(
    "path",
    ["/api/panel/show/card", "/api/panel/queue/card", "/api/renewals/durations"],
)
async def test_a_change_of_no_known_name_reaches_nothing(
    socket_path: Path, path: str
) -> None:
    response = await posted(socket_path, path)

    assert response.status_code == 404


async def test_a_change_with_no_process_listening_is_unavailable(
    socket_path: Path,
) -> None:
    response = await posted(socket_path, "/api/panel/unqueue")

    assert response.status_code == 503


@pytest.mark.parametrize(
    "path",
    ["/api/panel/show/genres", "/api/panel/unqueue", "/api/renewals/places"],
)
async def test_a_change_takes_a_post_alone(socket_path: Path, path: str) -> None:
    async with client_of(control_socket=socket_path) as http:
        response = await http.get(path)

    assert response.status_code == 405


async def test_a_change_from_another_origin_is_refused(socket_path: Path) -> None:
    async with listening(socket_path, screens := ScriptedScreens()):
        async with client_of(control_socket=socket_path) as http:
            response = await http.post(
                "/api/panel/show/genres", headers={"Origin": "http://evil.example"}
            )

    assert response.status_code == 403
    assert screens.changes == []


class ScriptedScreens(ScreenControl):
    def __init__(self, *, refusing: str | None = None):
        self._refusing = refusing
        self.changes: list[str] = []

    async def next_screen(self) -> ScreenReply:
        self.changes.append("next screen")
        return ScreenShown(IdleSlot.CLOCK)

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        if self._refusing is not None:
            return ScreenRefused(self._refusing)
        self.changes.append(f"set {slot}")
        return ScreenShown(slot)

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        self.changes.append(f"queue {slot}")
        return ScreenQueued(slot, IdleSlot.CLOCK)

    def unqueue_screen(self) -> QueueReply:
        self.changes.append("unqueue")
        return ScreenUnqueued(None)

    async def picture(self) -> PanelPicture:
        raise AssertionError("no change asks for a picture")


@asynccontextmanager
async def listening(
    socket_path: Path, screens: ScriptedScreens
) -> AsyncGenerator[None, None]:
    async def renewed(_: Report) -> str | None:
        screens.changes.append("renew places")
        return None

    async with (
        Renewals({Renewable.PLACES: renewed}, lambda _: None) as renewals,
        ControlServer(
            socket_path, Recorder(None), LiveObserver(), renewals, screens=screens
        ),
    ):
        yield


async def posted(socket_path: Path, path: str) -> httpx2.Response:
    async with client_of(control_socket=socket_path) as http:
        return await http.post(path)


async def test_a_screen_to_show_while_another_is_shown_is_refused(
    socket_path: Path,
) -> None:
    painting, painted = asyncio.Event(), asyncio.Event()

    class SlowScreens(ScriptedScreens):
        async def set_screen(self, slot: IdleSlot) -> ScreenReply:
            painting.set()
            await painted.wait()
            return await super().set_screen(slot)

    async with (
        listening(socket_path, SlowScreens()),
        client_of(control_socket=socket_path) as http,
    ):
        first = asyncio.create_task(http.post("/api/panel/show/genres"))
        await painting.wait()
        second = await http.post("/api/panel/show/clock")
        painted.set()

        assert (await first).status_code == 204
        assert second.status_code == 409
