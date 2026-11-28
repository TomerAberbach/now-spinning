import asyncio
import json
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from now_spinning.audio.recorder import Recorder
from now_spinning.control import ControlClient, ControlServer
from now_spinning.live_state import LiveObserver
from now_spinning.playback import PlaybackStarted
from now_spinning.web.live import LiveFeed
from tests.fakes import no_renewals


@pytest.fixture
def socket_path(short_tmp_path: Path) -> Path:
    return short_tmp_path / "control.sock"


async def test_a_client_is_sent_the_state_now_and_at_each_change(
    socket_path: Path,
) -> None:
    observer = LiveObserver()

    async with (
        serving(socket_path, observer),
        LiveFeed(ControlClient(socket_path)) as feed,
    ):
        events = feed.events()
        before = await until(events, lambda state: state is not None)
        observer.play(PlaybackStarted(datetime(2026, 1, 1, tzinfo=UTC)))
        after = await until(events, lambda state: state != before)

    assert [before["playing"]["kind"], after["playing"]["kind"]] == [
        "nothing",
        "unidentified",
    ]


async def test_the_state_is_null_while_nothing_listens(socket_path: Path) -> None:
    async with LiveFeed(ControlClient(socket_path)) as feed:
        state = state_of(await anext(feed.events()))

    assert state is None


async def test_the_state_is_null_once_the_process_stops_and_returns_with_it(
    socket_path: Path,
) -> None:
    async with LiveFeed(ControlClient(socket_path), retry_s=0.01) as feed:
        events = feed.events()
        async with serving(socket_path, LiveObserver()):
            await until(events, lambda state: state is not None)
        stopped = await until(events, lambda state: state is None)
        async with serving(socket_path, LiveObserver()):
            returned = await until(events, lambda state: state is not None)

    assert stopped is None
    assert returned is not None


async def test_a_process_that_goes_silent_is_taken_as_unreachable(
    socket_path: Path,
) -> None:
    async def answer_once(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readline()
        writer.write(b'{"live": {"playing": "before the silence"}}\n')

    server = await asyncio.start_unix_server(answer_once, socket_path)
    async with LiveFeed(ControlClient(socket_path), silence_s=0.05) as feed:
        events = feed.events()
        await until(events, lambda state: state is not None)
        silent = await until(events, lambda state: state is None)
    server.close()

    assert silent is None


async def test_clients_share_one_watch(socket_path: Path) -> None:
    connections = 0

    async def count(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections
        connections += 1
        writer.write(b'{"live": {}}\n')

    server = await asyncio.start_unix_server(count, socket_path)
    async with LiveFeed(ControlClient(socket_path)) as feed:
        for events in (feed.events(), feed.events(), feed.events()):
            await until(events, lambda state: state is not None)
    server.close()

    assert connections == 1


async def test_an_unchanged_state_is_repeated(socket_path: Path) -> None:
    async with LiveFeed(ControlClient(socket_path), keep_alive_s=0.01) as feed:
        events = feed.events()
        first = await anext(events)

        assert await anext(events) == first


def serving(socket_path: Path, observer: LiveObserver) -> ControlServer:
    return ControlServer(socket_path, Recorder(None), observer, no_renewals())


async def until(
    events: AsyncGenerator[bytes, None], accepts: Callable[[Any], bool]
) -> Any:
    async with asyncio.timeout(5):
        async for event in events:
            if event.startswith(b"data:") and accepts(state := state_of(event)):
                return state
    raise AssertionError("the stream ended")


def state_of(event: bytes) -> Any:
    return json.loads(event.removeprefix(b"data: "))
