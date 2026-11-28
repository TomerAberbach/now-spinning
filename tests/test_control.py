import asyncio
import contextlib
import json
import logging
import socket
import stat
import time
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.audio.recorder import (
    Recorder,
    RecordingRefused,
    RecordingSaved,
    RecordingStarted,
)
from now_spinning.config import AudioConfig
from now_spinning.control import (
    ControlClient,
    ControlServer,
    NoJournal,
    PanelPicture,
    QueueReply,
    RecordingReply,
    RequestNotUnderstood,
    ScreenControl,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from now_spinning.idle_slot import IdleSlot
from now_spinning.journal import JournalSnapshot, entries
from now_spinning.live_state import AudioState, LiveObserver, LiveState, encoded
from now_spinning.progress import Report
from now_spinning.renewal import (
    Renewable,
    RenewalRefused,
    Renewals,
    RenewalStarted,
)
from now_spinning.thread import to_thread
from tests.fakes import no_renewals


@pytest.fixture
def socket_path(short_tmp_path: Path) -> Path:
    return short_tmp_path / "control.sock"


async def test_a_recording_request_is_answered_when_it_starts_and_when_it_is_saved(
    journal_file: Path, socket_path: Path
) -> None:
    recording_path = journal_file.with_suffix(".wav")

    async with a_server(socket_path):
        replies = await requested(socket_path, 0.05)

    assert replies == [
        RecordingStarted(recording_path, 0.05),
        RecordingSaved(recording_path),
    ]


@pytest.mark.usefixtures("journal_file")
async def test_a_refused_recording_is_answered_with_why(socket_path: Path) -> None:
    async with a_server(socket_path):
        replies = await requested(socket_path, 0)

    assert [type(reply) for reply in replies] == [RecordingRefused]


@pytest.mark.parametrize(
    "request_line",
    [
        b"record please",
        b'{"set_screen": "card"}',
        b'{"set_screen": []}',
        b'{"queue_screen": "card"}',
        b'{"renew": []}',
        b"[" * 60_000,
        b'{"record_s": 1' + b"0" * 400 + b"}",
    ],
    ids=[
        "not JSON",
        "no idle screen",
        "a slot of another type",
        "no idle screen to queue",
        "a cache of another type",
        "nested too deep",
        "a number too large",
    ],
)
async def test_a_malformed_request_is_answered_and_journaled_as_one(
    journal_file: Path, socket_path: Path, request_line: bytes
) -> None:
    async with a_server(socket_path):
        reader, writer = await asyncio.open_unix_connection(socket_path)
        writer.write(request_line + b"\n")
        reply = json.loads(await reader.readline())
        writer.close()

    assert list(reply) == ["malformed"]
    kinds = [json.loads(line)["kind"] for line in journal_file.read_text().splitlines()]
    assert "control.malformed" in kinds
    assert "recording.refused" not in kinds


async def test_a_client_whose_request_is_malformed_reports_why(
    socket_path: Path,
) -> None:
    more_than_a_float_holds = 10**400

    async with a_server(socket_path):
        with pytest.raises(RequestNotUnderstood, match="send one line of"):
            await requested(socket_path, more_than_a_float_holds)


@pytest.mark.usefixtures("journal_file")
async def test_a_request_past_the_line_limit_is_dropped_unlogged(
    socket_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG, logger="asyncio"):
        async with a_server(socket_path):
            reply = await to_thread(lambda: sent_raw(socket_path, b"x" * 100_000))

    assert reply == b""
    assert caplog.messages == []


async def test_a_connection_that_hangs_up_unasked_is_closed_unjournaled(
    journal_file: Path, socket_path: Path
) -> None:
    async with a_server(socket_path):
        reply = await to_thread(lambda: hung_up(socket_path))

    assert reply == b""
    assert "control.malformed" not in journal_file.read_text()


async def test_a_snapshot_request_is_answered_with_the_held_entries_too(
    journal_file: Path, socket_path: Path
) -> None:
    journal.playback_began()
    journal.write(entries.GapHeld())

    async with a_server(socket_path):
        reply = await ControlClient(socket_path).snapshot()

    assert isinstance(reply, JournalSnapshot)
    assert reply.path == journal_file
    assert "gap.held" in [json.loads(line)["kind"] for line in reply.lines]
    assert "gap.held" not in journal_file.read_text()


@pytest.mark.parametrize("size", [2_000_000, 40_000_000])
async def test_a_snapshot_of_megabytes_is_answered_whole(
    journal_file: Path, socket_path: Path, size: int
) -> None:
    journal.write(entries.ControlUnavailable(path="x" * size, detail=""))

    async with a_server(socket_path):
        reply = await ControlClient(socket_path).snapshot()

    assert isinstance(reply, JournalSnapshot)
    assert list(reply.lines) == journal_file.read_text().splitlines()


async def test_a_snapshot_with_no_journal_files_says_so(socket_path: Path) -> None:
    async with a_server(socket_path):
        reply = await ControlClient(socket_path).snapshot()

    assert reply == NoJournal()


@pytest.mark.usefixtures("journal_file")
async def test_only_this_user_may_connect(socket_path: Path) -> None:
    async with a_server(socket_path):
        mode = stat.S_IMODE(socket_path.stat().st_mode)

    assert mode == 0o600


@pytest.mark.usefixtures("journal_file")
async def test_a_socket_left_by_a_crashed_process_is_taken_over(
    socket_path: Path,
) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as left_behind:
        left_behind.bind(str(socket_path))

    async with a_server(socket_path):
        replies = await requested(socket_path, 0)

    assert len(replies) == 1


@pytest.mark.usefixtures("journal_file")
async def test_a_second_process_leaves_the_first_ones_socket_alone(
    socket_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with a_server(socket_path):
        with caplog.at_level(logging.WARNING, logger="now_spinning"):
            async with a_server(socket_path):
                pass

        replies = await requested(socket_path, 0)

    assert caplog.messages[0].startswith("Control socket unavailable")
    assert len(replies) == 1


@pytest.mark.usefixtures("journal_file")
async def test_exit_removes_the_socket(socket_path: Path) -> None:
    async with a_server(socket_path):
        pass

    assert not socket_path.exists()


@pytest.mark.usefixtures("journal_file")
async def test_exit_leaves_a_socket_another_process_put_in_its_place(
    socket_path: Path,
) -> None:
    async with a_server(socket_path):
        socket_path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as replacement:
            replacement.bind(str(socket_path))

    assert socket_path.exists()


@pytest.mark.usefixtures("journal_file")
async def test_a_recording_with_no_device_to_record_is_refused(
    socket_path: Path,
) -> None:
    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals()
    ):
        replies = await requested(socket_path, 0.05)

    assert [type(reply) for reply in replies] == [RecordingRefused]


async def test_a_snapshot_needs_no_device(
    journal_file: Path, socket_path: Path
) -> None:
    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals()
    ):
        reply = await ControlClient(socket_path).snapshot()

    assert isinstance(reply, JournalSnapshot)
    assert reply.path == journal_file


async def test_a_next_screen_request_is_answered_with_the_screen_shown(
    socket_path: Path,
) -> None:
    screens = FakeScreens(ScreenShown("distance"))

    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals(), screens=screens
    ):
        reply = await ControlClient(socket_path).next_screen()

    assert reply == ScreenShown("distance")
    assert screens.asked == 1


async def test_a_next_screen_request_with_no_panel_is_refused(
    socket_path: Path,
) -> None:
    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals()
    ):
        reply = await ControlClient(socket_path).next_screen()

    assert isinstance(reply, ScreenRefused)


async def test_a_set_screen_request_passes_the_slot_on(socket_path: Path) -> None:
    screens = FakeScreens(ScreenShown("origins"))

    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals(), screens=screens
    ):
        reply = await ControlClient(socket_path).set_screen(IdleSlot.ORIGINS)

    assert reply == ScreenShown("origins")
    assert screens.slots == [IdleSlot.ORIGINS]


async def test_a_set_screen_request_with_no_panel_is_refused(
    socket_path: Path,
) -> None:
    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals()
    ):
        reply = await ControlClient(socket_path).set_screen(IdleSlot.ORIGINS)

    assert isinstance(reply, ScreenRefused)


async def test_queue_requests_are_passed_on_and_answered(socket_path: Path) -> None:
    screens = FakeScreens(ScreenShown("unused"))

    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals(), screens=screens
    ):
        replies = [
            await ControlClient(socket_path).queue_screen(IdleSlot.CLOCK),
            await ControlClient(socket_path).queue_screen(IdleSlot.TRACE),
            await ControlClient(socket_path).unqueue_screen(),
            await ControlClient(socket_path).unqueue_screen(),
        ]

    assert replies == [
        ScreenQueued(IdleSlot.CLOCK, None),
        ScreenQueued(IdleSlot.TRACE, IdleSlot.CLOCK),
        ScreenUnqueued(IdleSlot.TRACE),
        ScreenUnqueued(None),
    ]


async def test_a_queue_request_with_no_panel_is_refused(socket_path: Path) -> None:
    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals()
    ):
        reply = await ControlClient(socket_path).queue_screen(IdleSlot.CLOCK)

    assert isinstance(reply, ScreenRefused)


async def test_a_renewal_request_is_started_and_another_meanwhile_refused(
    socket_path: Path,
) -> None:
    async def never(_: Report) -> str | None:
        await asyncio.Event().wait()

    async with (
        Renewals({Renewable.PLACES: never}, lambda _: None) as renewals,
        ControlServer(socket_path, Recorder(None), LiveObserver(), renewals),
    ):
        first = await ControlClient(socket_path).renew(Renewable.PLACES)
        second = await ControlClient(socket_path).renew(Renewable.PLACES)

    assert first == RenewalStarted(Renewable.PLACES)
    assert isinstance(second, RenewalRefused)


async def test_a_watch_is_answered_with_the_state_now_and_at_each_change(
    socket_path: Path,
) -> None:
    async with (
        LiveObserver() as live_observer,
        ControlServer(socket_path, Recorder(None), live_observer, no_renewals()),
    ):
        states = ControlClient(socket_path).watch()
        first = await anext(states)
        journal.write(entries.AudioDroppedBlocks(total=2, since_last=2))
        second = await anext(states)

    assert [first, second] == [
        encoded(LiveState()),
        encoded(LiveState(AudioState(dropped_blocks=2))),
    ]


async def test_a_server_exits_while_a_client_watches(socket_path: Path) -> None:
    async with (
        LiveObserver() as live_observer,
        ControlServer(socket_path, Recorder(None), live_observer, no_renewals()),
    ):
        states = ControlClient(socket_path).watch()
        await anext(states)

    assert await anext(states, None) is None


async def test_a_server_exits_while_the_panel_never_answers(socket_path: Path) -> None:
    server = ControlServer(
        socket_path,
        Recorder(None),
        LiveObserver(),
        no_renewals(),
        screens=HungScreens(),
        exit_grace_s=0.05,
    )
    await server.__aenter__()
    _, writer = await asyncio.open_unix_connection(str(socket_path))
    writer.write(b'{"set_screen": "clock"}\n')
    await asyncio.sleep(0.1)

    try:
        await asyncio.wait_for(server.__aexit__(None, None, None), timeout=2)
    finally:
        writer.close()


class HungScreens(ScreenControl):
    async def next_screen(self) -> ScreenReply:
        raise NotImplementedError

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        await asyncio.Event().wait()
        raise AssertionError

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        raise NotImplementedError

    def unqueue_screen(self) -> QueueReply:
        raise NotImplementedError

    async def picture(self) -> PanelPicture:
        raise NotImplementedError


async def test_a_server_exits_while_a_watcher_has_stopped_reading(
    socket_path: Path,
) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as watcher:
        async with (
            LiveObserver() as live_observer,
            ControlServer(socket_path, Recorder(None), live_observer, no_renewals()),
        ):
            watcher.connect(str(socket_path))
            watcher.sendall(b'{"watch": true}\n')
            await to_thread(lambda: watcher.recv(1))
            for total in range(1, 4000):
                journal.write(entries.AudioDroppedBlocks(total=total, since_last=1))
                await asyncio.sleep(0)
            started = time.monotonic()

    assert time.monotonic() - started < 2


async def test_a_watch_asked_for_as_the_server_exits_is_not_answered(
    socket_path: Path,
) -> None:
    server = ControlServer(socket_path, Recorder(None), LiveObserver(), no_renewals())
    await server.__aenter__()
    reader, writer = await asyncio.open_unix_connection(socket_path)
    await asyncio.sleep(0.05)
    exiting = asyncio.create_task(server.__aexit__(None, None, None))
    await asyncio.sleep(0.05)

    writer.write(b'{"watch": true}\n')

    assert await asyncio.wait_for(reader.read(), timeout=2) == b""
    await asyncio.wait_for(exiting, timeout=2)
    writer.close()


class FakeScreens(ScreenControl):
    def __init__(self, reply: ScreenReply):
        self._reply = reply
        self.asked = 0
        self.slots: list[IdleSlot] = []
        self.queued: IdleSlot | None = None

    async def next_screen(self) -> ScreenReply:
        self.asked += 1
        return self._reply

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        self.slots.append(slot)
        return self._reply

    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        replaced, self.queued = self.queued, slot
        return ScreenQueued(slot, replaced)

    def unqueue_screen(self) -> QueueReply:
        slot, self.queued = self.queued, None
        return ScreenUnqueued(slot)

    async def picture(self) -> PanelPicture:
        return PanelPicture(b"a png")


async def test_a_picture_request_is_answered_with_the_panels(socket_path: Path) -> None:
    screens = FakeScreens(ScreenShown("genres"))

    async with ControlServer(
        socket_path, Recorder(None), LiveObserver(), no_renewals(), screens=screens
    ):
        picture = await ControlClient(socket_path).picture()

    assert picture == PanelPicture(b"a png")


async def test_a_picture_request_with_no_panel_is_refused(socket_path: Path) -> None:
    async with a_server(socket_path):
        picture = await ControlClient(socket_path).picture()

    assert picture == ScreenRefused("the e-ink panel is off")


async def test_a_reply_missing_a_field_is_malformed(socket_path: Path) -> None:
    async def reply_without_a_duration(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        await reader.readline()
        writer.write(b'{"started": "side-a.wav"}\n')
        await writer.drain()
        writer.close()

    server = await asyncio.start_unix_server(
        reply_without_a_duration, path=str(socket_path)
    )
    async with server:
        with pytest.raises(ValueError, match="malformed reply"):
            await requested(socket_path, 60)


def sent_raw(socket_path: Path, request: bytes) -> bytes:
    """What the server replies to ``request``, sent whole however early it hangs
    up."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(str(socket_path))
        with contextlib.suppress(OSError):
            connection.sendall(request + b"\n")
        try:
            return connection.recv(1024)
        except ConnectionResetError:
            return b""


def hung_up(socket_path: Path) -> bytes:
    """What the server replies to a connection that sends nothing before
    hanging up."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect(str(socket_path))
        connection.shutdown(socket.SHUT_WR)
        return connection.recv(1024)


def a_server(socket_path: Path) -> ControlServer:
    return ControlServer(
        socket_path,
        Recorder(AudioConfig(sample_rate=8000, channels=1)),
        LiveObserver(),
        no_renewals(),
    )


async def requested(socket_path: Path, record_s: float) -> list[RecordingReply]:
    return [reply async for reply in ControlClient(socket_path).record(record_s)]
