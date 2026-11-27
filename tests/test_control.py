import asyncio
import contextlib
import json
import logging
import socket
import stat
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
    ControlServer,
    NoJournal,
    QueueReply,
    Reply,
    ScreenControl,
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
    request_next_screen,
    request_queue_screen,
    request_recording,
    request_set_screen,
    request_snapshot,
    request_unqueue_screen,
)
from now_spinning.idle_slot import IdleSlot
from now_spinning.journal import JournalSnapshot, entries
from now_spinning.thread import to_thread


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
    ],
)
@pytest.mark.usefixtures("journal_file")
async def test_a_malformed_request_is_refused(
    socket_path: Path, request_line: bytes
) -> None:
    async with a_server(socket_path):
        reader, writer = await asyncio.open_unix_connection(socket_path)
        writer.write(request_line + b"\n")
        reply = json.loads(await reader.readline())
        writer.close()

    assert reply["refused"] == "malformed"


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
    assert "recording.refused" not in journal_file.read_text()


async def test_a_snapshot_request_is_answered_with_the_held_entries_too(
    journal_file: Path, socket_path: Path
) -> None:
    journal.playback_began()
    journal.write(entries.GapHeld())

    async with a_server(socket_path):
        reply = await to_thread(lambda: request_snapshot(socket_path))

    assert isinstance(reply, JournalSnapshot)
    assert reply.path == journal_file
    assert "gap.held" in [json.loads(line)["kind"] for line in reply.lines]
    assert "gap.held" not in journal_file.read_text()


async def test_a_snapshot_with_no_journal_files_says_so(socket_path: Path) -> None:
    async with a_server(socket_path):
        reply = await to_thread(lambda: request_snapshot(socket_path))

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
    async with ControlServer(socket_path, Recorder(None)):
        replies = await requested(socket_path, 0.05)

    assert [type(reply) for reply in replies] == [RecordingRefused]


async def test_a_snapshot_needs_no_device(
    journal_file: Path, socket_path: Path
) -> None:
    async with ControlServer(socket_path, Recorder(None)):
        reply = await to_thread(lambda: request_snapshot(socket_path))

    assert isinstance(reply, JournalSnapshot)
    assert reply.path == journal_file


async def test_a_next_screen_request_is_answered_with_the_screen_shown(
    socket_path: Path,
) -> None:
    screens = FakeScreens(ScreenShown("distance"))

    async with ControlServer(socket_path, Recorder(None), screens=screens):
        reply = await to_thread(lambda: request_next_screen(socket_path))

    assert reply == ScreenShown("distance")
    assert screens.asked == 1


async def test_a_next_screen_request_with_no_panel_is_refused(
    socket_path: Path,
) -> None:
    async with ControlServer(socket_path, Recorder(None)):
        reply = await to_thread(lambda: request_next_screen(socket_path))

    assert isinstance(reply, ScreenRefused)


async def test_a_set_screen_request_passes_the_slot_on(socket_path: Path) -> None:
    screens = FakeScreens(ScreenShown("origins"))

    async with ControlServer(socket_path, Recorder(None), screens=screens):
        reply = await to_thread(
            lambda: request_set_screen(socket_path, IdleSlot.ORIGINS)
        )

    assert reply == ScreenShown("origins")
    assert screens.slots == [IdleSlot.ORIGINS]


async def test_a_set_screen_request_with_no_panel_is_refused(
    socket_path: Path,
) -> None:
    async with ControlServer(socket_path, Recorder(None)):
        reply = await to_thread(
            lambda: request_set_screen(socket_path, IdleSlot.ORIGINS)
        )

    assert isinstance(reply, ScreenRefused)


async def test_queue_requests_are_passed_on_and_answered(socket_path: Path) -> None:
    screens = FakeScreens(ScreenShown("unused"))

    async with ControlServer(socket_path, Recorder(None), screens=screens):
        replies = [
            await to_thread(lambda: request_queue_screen(socket_path, IdleSlot.CLOCK)),
            await to_thread(lambda: request_queue_screen(socket_path, IdleSlot.TRACE)),
            await to_thread(lambda: request_unqueue_screen(socket_path)),
            await to_thread(lambda: request_unqueue_screen(socket_path)),
        ]

    assert replies == [
        ScreenQueued(IdleSlot.CLOCK, None),
        ScreenQueued(IdleSlot.TRACE, IdleSlot.CLOCK),
        ScreenUnqueued(IdleSlot.TRACE),
        ScreenUnqueued(None),
    ]


async def test_a_queue_request_with_no_panel_is_refused(socket_path: Path) -> None:
    async with ControlServer(socket_path, Recorder(None)):
        reply = await to_thread(
            lambda: request_queue_screen(socket_path, IdleSlot.CLOCK)
        )

    assert isinstance(reply, ScreenRefused)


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
        socket_path, Recorder(AudioConfig(sample_rate=8000, channels=1))
    )


async def requested(socket_path: Path, record_s: float) -> list[Reply]:
    """The client blocks, so it runs on a thread of its own."""
    return await to_thread(lambda: list(request_recording(socket_path, record_s)))
