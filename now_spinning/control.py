"""A client sends one JSON line over the Unix socket and reads JSON lines back
until the process closes the connection."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from . import journal
from .audio.recorder import (
    Recorder,
    RecordingFailed,
    RecordingRefused,
    RecordingSaved,
    RecordingStarted,
)
from .files import as_array, as_object
from .journal import JournalSnapshot, entries
from .thread import to_thread


class ControlServer:
    def __init__(self, path: Path, recorder: Recorder):
        self._path = path
        self._recorder = recorder
        self._listening: _Listening | None = None

    async def __aenter__(self) -> Self:
        try:
            if await _answers(self._path):
                self._unavailable("another process is listening on it")
                return self
            self._listening = await self._listen()
        except OSError as error:
            self._unavailable(str(error))
            return self
        journal.write(entries.ControlListening(path=str(self._path)))
        return self

    def _unavailable(self, detail: str) -> None:
        journal.write(entries.ControlUnavailable(path=str(self._path), detail=detail))

    async def _listen(self) -> _Listening:
        """Binds under a name of its own and renames the socket into place once
        only this user may connect to it. The rename also replaces a socket a
        crashed process left behind."""
        staging = self._path.with_name(f".{self._path.name}.{os.getpid()}")
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            staging.unlink(missing_ok=True)
            listening.bind(str(staging))
            os.chmod(staging, 0o600)
            inode = staging.stat().st_ino
            os.replace(staging, self._path)
        except OSError:
            listening.close()
            staging.unlink(missing_ok=True)
            raise
        server = await asyncio.start_unix_server(self._serve, sock=listening)
        return _Listening(server, inode)

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request = await asyncio.wait_for(reader.readline(), _REQUEST_GRACE_S)
            if not request:
                return
            async for reply in self._replies(request):
                writer.write(_encode(reply))
                await writer.drain()
        except (OSError, TimeoutError, ValueError):
            # The client went quiet or sent a line past the reader's limit, and
            # there is no one left to answer.
            pass
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="control"))
        finally:
            writer.close()

    async def _replies(self, request: bytes) -> AsyncIterator[Reply]:
        match _parsed(request):
            case None:
                yield RecordingRefused(
                    "malformed",
                    'send one line of {"record_s": <seconds>} or {"snapshot": true}',
                ).journaled()
            case _SnapshotRequest():
                snapshot = await to_thread(journal.snapshot)
                yield NoJournal() if snapshot is None else snapshot
            case record_s:
                async for reply in self._recording(record_s):
                    yield reply

    async def _recording(self, record_s: float) -> AsyncIterator[Reply]:
        started = self._recorder.record(record_s)
        yield started
        if isinstance(started, RecordingRefused):
            return
        # Shielded, so a client that hangs up leaves the recording running.
        yield await asyncio.shield(started.finished)

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        listening, self._listening = self._listening, None
        if listening is None:
            return
        listening.server.close()
        await listening.server.wait_closed()
        self._remove_own_socket(listening.inode)

    def _remove_own_socket(self, inode: int) -> None:
        """Leaves the path alone where a process that started alongside this
        one has renamed its own socket over this one's since."""
        with contextlib.suppress(FileNotFoundError):
            if self._path.stat().st_ino == inode:
                self._path.unlink()


@dataclass(frozen=True)
class _Listening:
    server: asyncio.Server
    inode: int
    """The socket's, so exit removes only the socket this process put there."""


async def _answers(path: Path) -> bool:
    try:
        _, writer = await asyncio.open_unix_connection(path)
    except OSError:
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


@dataclass(frozen=True)
class _SnapshotRequest: ...


def _parsed(request: bytes) -> float | _SnapshotRequest | None:
    """The seconds a recording is asked for, a snapshot request, or None for
    anything else."""
    try:
        raw = as_object(json.loads(request))
    except ValueError:
        return None
    if raw.get("snapshot") is True:
        return _SnapshotRequest()
    record_s = raw.get("record_s")
    if isinstance(record_s, bool) or not isinstance(record_s, int | float):
        return None
    return float(record_s)


_REQUEST_GRACE_S = 5.0
"""How long a connection may wait before sending its request, so one that
sends nothing cannot hold the server open at exit."""


def request_recording(path: Path, record_s: float) -> Iterator[RecordingReply]:
    """Raises OSError when nothing is listening at ``path``. Reading the
    replies raises OSError or ValueError when the connection breaks."""
    return (_recording_reply(reply) for reply in _request(path, {"record_s": record_s}))


def _recording_reply(reply: Reply) -> RecordingReply:
    if isinstance(reply, JournalSnapshot | NoJournal):
        raise ValueError(f"not a recording reply: {reply}")
    return reply


def request_snapshot(path: Path) -> Callable[[], JournalSnapshot | NoJournal]:
    """Raises OSError when nothing is listening at ``path``. The function
    returned reads the reply, and raises OSError or ValueError when the
    connection breaks before it."""
    replies = _request(path, {"snapshot": True})
    return lambda: _snapshot_reply(replies)


def _snapshot_reply(replies: Iterator[Reply]) -> JournalSnapshot | NoJournal:
    for reply in replies:
        if isinstance(reply, JournalSnapshot | NoJournal):
            return reply
        raise ValueError(f"not a snapshot: {reply}")
    raise ValueError("the process closed the connection without a reply")


def _request(path: Path, request: dict[str, Any]) -> Iterator[Reply]:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(str(path))
        connection.sendall(json.dumps(request).encode() + b"\n")
    except OSError:
        connection.close()
        raise
    return _replies_on(connection)


def _replies_on(connection: socket.socket) -> Iterator[Reply]:
    with connection, connection.makefile("r", encoding="utf-8") as replies:
        for line in replies:
            yield _decode(as_object(json.loads(line)))


@dataclass(frozen=True)
class NoJournal:
    """The process writes no journal files."""


RecordingReply = RecordingStarted | RecordingSaved | RecordingFailed | RecordingRefused
Reply = RecordingReply | JournalSnapshot | NoJournal


def _encode(reply: Reply) -> bytes:
    match reply:
        case RecordingStarted(path=path, record_s=record_s):
            raw: dict[str, Any] = {"started": str(path), "record_s": record_s}
        case RecordingSaved(path=path):
            raw = {"saved": str(path)}
        case RecordingFailed(detail=detail):
            raw = {"failed": detail}
        case RecordingRefused(reason=reason, detail=detail):
            raw = {"refused": reason, "detail": detail}
        case JournalSnapshot(path=path, lines=lines):
            raw = {"snapshot": str(path), "lines": list(lines)}
        case NoJournal():
            raw = {"no_journal": True}
    return json.dumps(raw).encode() + b"\n"


def _decode(raw: dict[str, Any]) -> Reply:
    """Raises ValueError for a reply of no known kind, or missing a field its
    kind requires."""
    match raw:
        case {"started": str(path), "record_s": int() | float() as record_s}:
            return RecordingStarted(Path(path), float(record_s))
        case {"saved": str(path)}:
            return RecordingSaved(Path(path))
        case {"failed": str(detail)}:
            return RecordingFailed(detail)
        case {"refused": str(reason), "detail": str(detail)}:
            return RecordingRefused(reason, detail)
        case {"snapshot": str(path), "lines": list()}:
            return JournalSnapshot(
                Path(path), tuple(str(line) for line in as_array(raw["lines"]))
            )
        case {"no_journal": True}:
            return NoJournal()
        case _:
            raise ValueError(f"malformed reply: {raw}")
