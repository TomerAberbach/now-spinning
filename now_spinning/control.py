"""A client sends one JSON line over the Unix socket and reads JSON lines back
until the process closes the connection."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
from collections.abc import AsyncIterator, Iterator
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
from .files import as_object
from .journal import entries


class ControlServer:
    def __init__(self, path: Path, recorder: Recorder):
        self._path = path
        self._recorder = recorder
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> Self:
        try:
            if await _answers(self._path):
                self._unavailable("another process is listening on it")
                return self
            self._server = await self._listen()
        except OSError as error:
            self._unavailable(str(error))
            return self
        journal.write(entries.ControlListening(path=str(self._path)))
        return self

    def _unavailable(self, detail: str) -> None:
        journal.write(entries.ControlUnavailable(path=str(self._path), detail=detail))

    async def _listen(self) -> asyncio.Server:
        """Binds under a name of its own and renames the socket into place once
        only this user may connect to it. The rename also replaces a socket a
        crashed process left behind."""
        staging = self._path.with_name(f".{self._path.name}.{os.getpid()}")
        listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            staging.unlink(missing_ok=True)
            listening.bind(str(staging))
            os.chmod(staging, 0o600)
            os.replace(staging, self._path)
        except OSError:
            listening.close()
            staging.unlink(missing_ok=True)
            raise
        return await asyncio.start_unix_server(self._serve, sock=listening)

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            request = await asyncio.wait_for(reader.readline(), _REQUEST_GRACE_S)
            async for reply in self._replies(request):
                writer.write(_encode(reply))
                await writer.drain()
        except (OSError, TimeoutError, ValueError):
            # The client hung up, went quiet, or sent a line past the reader's
            # limit, and there is no one left to answer.
            pass
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="control"))
        finally:
            writer.close()

    async def _replies(self, request: bytes) -> AsyncIterator[Reply]:
        record_s = _record_s(request)
        if record_s is None:
            yield RecordingRefused(
                "malformed", 'send one line of {"record_s": <seconds>}'
            ).journaled()
            return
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
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()
        self._server = None
        self._path.unlink(missing_ok=True)


async def _answers(path: Path) -> bool:
    try:
        _, writer = await asyncio.open_unix_connection(path)
    except OSError:
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


def _record_s(request: bytes) -> float | None:
    try:
        record_s = as_object(json.loads(request)).get("record_s")
    except ValueError:
        return None
    if isinstance(record_s, bool) or not isinstance(record_s, int | float):
        return None
    return float(record_s)


_REQUEST_GRACE_S = 5.0
"""How long a connection may wait before sending its request, so one that
sends nothing cannot hold the server open at exit."""


def request_recording(path: Path, record_s: float) -> Iterator[Reply]:
    """Raises OSError when nothing is listening at ``path``. Reading the
    replies raises OSError or ValueError when the connection breaks."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(str(path))
        connection.sendall(json.dumps({"record_s": record_s}).encode() + b"\n")
    except OSError:
        connection.close()
        raise
    return _replies_on(connection)


def _replies_on(connection: socket.socket) -> Iterator[Reply]:
    with connection, connection.makefile("r", encoding="utf-8") as replies:
        for line in replies:
            yield _decode(as_object(json.loads(line)))


Reply = RecordingStarted | RecordingSaved | RecordingFailed | RecordingRefused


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
    return json.dumps(raw).encode() + b"\n"


def _decode(raw: dict[str, Any]) -> Reply:
    if "started" in raw:
        return RecordingStarted(Path(raw["started"]), float(raw["record_s"]))
    if "saved" in raw:
        return RecordingSaved(Path(raw["saved"]))
    if "failed" in raw:
        return RecordingFailed(str(raw["failed"]))
    return RecordingRefused(str(raw.get("refused")), str(raw.get("detail")))
