"""A client sends one JSON line over the Unix socket and reads JSON lines back
until the process closes the connection."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import socket
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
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
from .idle_slot import ROTATION, IdleSlot
from .journal import JournalSnapshot, entries
from .live_state import LiveObserver, encoded
from .renewal import (
    Renewable,
    RenewalRefused,
    RenewalReply,
    Renewals,
    RenewalStarted,
)
from .thread import to_thread


class ScreenControl(ABC):
    @abstractmethod
    async def next_screen(self) -> ScreenReply:
        """Show the idle rotation's next screen now, night or not."""
        ...

    @abstractmethod
    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        """Show ``slot``'s screen now, night or not. The rotation moves on from
        it."""
        ...

    @abstractmethod
    def queue_screen(self, slot: IdleSlot) -> QueueReply:
        """Show ``slot``'s screen at the rotation's next move, in place of any
        queued before it."""
        ...

    @abstractmethod
    def unqueue_screen(self) -> QueueReply: ...

    @abstractmethod
    async def picture(self) -> PanelPicture:
        """What the panel was last painted with."""
        ...


@dataclass(frozen=True)
class ScreenShown:
    screen: str


@dataclass(frozen=True)
class ScreenRefused:
    detail: str


ScreenReply = ScreenShown | ScreenRefused


@dataclass(frozen=True)
class ScreenQueued:
    slot: IdleSlot
    replaced: IdleSlot | None


@dataclass(frozen=True)
class ScreenUnqueued:
    slot: IdleSlot | None
    """None where nothing was queued."""


QueueReply = ScreenQueued | ScreenUnqueued | ScreenRefused


@dataclass(frozen=True)
class PanelPicture:
    png: bytes | None
    """Upright, and None before the first paint."""


@dataclass(frozen=True)
class LiveUpdate:
    raw: dict[str, Any]
    """The live state, as JSON holds it."""


class ControlServer:
    def __init__(
        self,
        path: Path,
        recorder: Recorder,
        live_observer: LiveObserver,
        renewals: Renewals,
        *,
        screens: ScreenControl | None = None,
        exit_grace_s: float = 5.0,
    ):
        """``screens`` is the panel's, and None where there is no panel.
        ``exit_grace_s`` is how long a client still being answered may hold the
        server open at exit."""
        self._path = path
        self._recorder = recorder
        self._live_observer = live_observer
        self._renewals = renewals
        self._screens = screens
        self._exit_grace_s = exit_grace_s
        self._serving: set[asyncio.Task[None]] = set()
        self._watching: set[asyncio.Task[None]] = set()
        self._closing = False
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
        _keep_while_running(self._serving)
        try:
            request = await asyncio.wait_for(reader.readline(), _REQUEST_GRACE_S)
            if not request:
                return
            async for reply in self._replies(request):
                writer.write(_encode(reply))
                await writer.drain()
        except asyncio.CancelledError:
            # A close waits for what the client has yet to read, which one that
            # stopped reading never does.
            writer.transport.abort()
            raise
        except (OSError, TimeoutError, ValueError):
            # The client went quiet or sent a line past the reader's limit, and
            # there is no one left to answer.
            pass
        except Exception as error:
            journal.write(entries.OffloadFailed.of(error, task="control"))
        finally:
            writer.close()

    async def _replies(self, request: bytes) -> AsyncIterator[Reply]:
        match _parsed(request):
            case None:
                yield RecordingRefused(
                    "malformed",
                    'send one line of {"record_s": <seconds>}, {"snapshot": true}, '
                    '{"next_screen": true}, {"set_screen": <slot>}, '
                    '{"queue_screen": <slot>}, {"unqueue_screen": true}, '
                    '{"watch": true}, {"picture": true} or {"renew": <cache>}',
                ).journaled()
            case _SnapshotRequest():
                snapshot = await to_thread(journal.snapshot)
                yield NoJournal() if snapshot is None else snapshot
            case Renewable() as renewable:
                yield self._renewals.request(renewable)
            case _PictureRequest():
                screens = self._screens
                yield _PANEL_OFF if screens is None else await screens.picture()
            case _ScreenRequest() | _QueueRequest() as panel_request:
                yield await self._panel_reply(panel_request)
            case _WatchRequest():
                if self._closing:
                    return
                # A watch ends only with its client, so it would use up the grace.
                _keep_while_running(self._watching)
                async with contextlib.aclosing(
                    self._live_observer.watch()
                ) as live_states:
                    async for live_state in live_states:
                        yield LiveUpdate(encoded(live_state))
            case record_s:
                async for reply in self._recording(record_s):
                    yield reply

    async def _panel_reply(
        self, request: _ScreenRequest | _QueueRequest
    ) -> ScreenReply | QueueReply:
        screens = self._screens
        if screens is None:
            return _PANEL_OFF
        match request:
            case _ScreenRequest(slot=IdleSlot() as slot):
                return await screens.set_screen(slot)
            case _ScreenRequest():
                return await screens.next_screen()
            case _QueueRequest(slot=IdleSlot() as slot):
                return screens.queue_screen(slot)
            case _QueueRequest():
                return screens.unqueue_screen()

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
        self._closing = True
        listening.server.close()
        for task in self._watching:
            task.cancel()
        if self._serving:
            await asyncio.wait(self._serving, timeout=self._exit_grace_s)
        for task in self._serving:
            task.cancel()
        await listening.server.wait_closed()
        self._remove_own_socket(listening.inode)

    def _remove_own_socket(self, inode: int) -> None:
        """Leaves the path alone where a process that started alongside this
        one has renamed its own socket over this one's since."""
        with contextlib.suppress(FileNotFoundError):
            if self._path.stat().st_ino == inode:
                self._path.unlink()


_PANEL_OFF = ScreenRefused("the e-ink panel is off")


def _keep_while_running(tasks: set[asyncio.Task[None]]) -> None:
    """Adds the current task to ``tasks`` until it ends."""
    task = asyncio.current_task()
    if task is not None:
        tasks.add(task)
        task.add_done_callback(tasks.discard)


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


@dataclass(frozen=True)
class _WatchRequest: ...


@dataclass(frozen=True)
class _PictureRequest: ...


@dataclass(frozen=True)
class _ScreenRequest:
    slot: IdleSlot | None
    """None for the idle rotation's next screen."""


@dataclass(frozen=True)
class _QueueRequest:
    slot: IdleSlot | None
    """None to empty the queue."""


def _parsed(
    request: bytes,
) -> (
    float
    | _SnapshotRequest
    | _WatchRequest
    | _PictureRequest
    | _ScreenRequest
    | _QueueRequest
    | Renewable
    | None
):
    """The seconds a recording is asked for, a snapshot, watch, picture, screen,
    queue or renewal request, or None for anything else."""
    try:
        raw = as_object(json.loads(request))
    except (ValueError, RecursionError):
        return None
    if raw.get("snapshot") is True:
        return _SnapshotRequest()
    if (name := raw.get("renew")) in tuple(Renewable):
        return Renewable(name)
    if raw.get("watch") is True:
        return _WatchRequest()
    if raw.get("picture") is True:
        return _PictureRequest()
    if raw.get("next_screen") is True:
        return _ScreenRequest(None)
    if (name := raw.get("set_screen")) in ROTATION:
        return _ScreenRequest(IdleSlot(name))
    if (name := raw.get("queue_screen")) in ROTATION:
        return _QueueRequest(IdleSlot(name))
    if raw.get("unqueue_screen") is True:
        return _QueueRequest(None)
    record_s = raw.get("record_s")
    if isinstance(record_s, bool) or not isinstance(record_s, int | float):
        return None
    try:
        return float(record_s)
    except OverflowError:
        return None


_REQUEST_GRACE_S = 5.0
"""How long a connection may wait before sending its request, so one that
sends nothing cannot hold the server open at exit."""


def request_recording(path: Path, record_s: float) -> Iterator[RecordingReply]:
    return (_recording_reply(reply) for reply in _request(path, {"record_s": record_s}))


def _recording_reply(reply: Reply) -> RecordingReply:
    if not isinstance(
        reply, RecordingStarted | RecordingSaved | RecordingFailed | RecordingRefused
    ):
        raise ValueError(f"not a recording reply: {reply}")
    return reply


def request_snapshot(path: Path) -> JournalSnapshot | NoJournal:
    reply = _single_reply(path, {"snapshot": True})
    if not isinstance(reply, JournalSnapshot | NoJournal):
        raise ValueError(f"not a snapshot: {reply}")
    return reply


def request_renewal(path: Path, renewable: Renewable) -> RenewalReply:
    return _as_renewal_reply(_single_reply(path, {"renew": renewable}))


def request_watch(path: Path) -> Iterator[dict[str, Any]]:
    """The state now and at each change, until the process stops."""
    return (_live(reply) for reply in _request(path, {"watch": True}))


def _live(reply: Reply) -> dict[str, Any]:
    if not isinstance(reply, LiveUpdate):
        raise ValueError(f"not a live state: {reply}")
    return reply.raw


def request_next_screen(path: Path) -> ScreenReply:
    return _as_screen_reply(_single_reply(path, {"next_screen": True}))


def request_set_screen(path: Path, slot: IdleSlot) -> ScreenReply:
    return _as_screen_reply(_single_reply(path, {"set_screen": slot}))


def request_queue_screen(path: Path, slot: IdleSlot) -> QueueReply:
    return _as_queue_reply(_single_reply(path, {"queue_screen": slot}))


def request_unqueue_screen(path: Path) -> QueueReply:
    return _as_queue_reply(_single_reply(path, {"unqueue_screen": True}))


def _as_renewal_reply(reply: Reply) -> RenewalReply:
    if not isinstance(reply, RenewalStarted | RenewalRefused):
        raise ValueError(f"not a renewal reply: {reply}")
    return reply


def _as_queue_reply(reply: Reply) -> QueueReply:
    if not isinstance(reply, ScreenQueued | ScreenUnqueued | ScreenRefused):
        raise ValueError(f"not a queue reply: {reply}")
    return reply


def _as_screen_reply(reply: Reply) -> ScreenReply:
    if not isinstance(reply, ScreenShown | ScreenRefused):
        raise ValueError(f"not a screen reply: {reply}")
    return reply


def _single_reply(path: Path, request: dict[str, Any]) -> Reply:
    for reply in _request(path, request):
        return reply
    raise ValueError(_UNANSWERED)


_UNANSWERED = "the process closed the connection without a reply"


class ControlClient:
    """Asks a running process over its socket from a loop. Cancelling a call
    closes its connection."""

    def __init__(self, path: Path):
        self._path = path

    async def watch(self) -> AsyncGenerator[dict[str, Any], None]:
        """The state now and at each change, until the process stops."""
        async with contextlib.aclosing(self._replies({"watch": True})) as replies:
            async for reply in replies:
                yield _live(reply)

    async def next_screen(self) -> ScreenReply:
        return _as_screen_reply(await self._reply({"next_screen": True}))

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        return _as_screen_reply(await self._reply({"set_screen": slot}))

    async def queue_screen(self, slot: IdleSlot) -> QueueReply:
        return _as_queue_reply(await self._reply({"queue_screen": slot}))

    async def unqueue_screen(self) -> QueueReply:
        return _as_queue_reply(await self._reply({"unqueue_screen": True}))

    async def renew(self, renewable: Renewable) -> RenewalReply:
        return _as_renewal_reply(await self._reply({"renew": renewable}))

    async def picture(self) -> PanelPicture | ScreenRefused:
        reply = await self._reply({"picture": True})
        if not isinstance(reply, PanelPicture | ScreenRefused):
            raise ValueError(f"not a picture: {reply}")
        return reply

    async def _reply(self, request: dict[str, Any]) -> Reply:
        async with contextlib.aclosing(self._replies(request)) as replies:
            async for reply in replies:
                return reply
        raise ValueError(_UNANSWERED)

    async def _replies(self, request: dict[str, Any]) -> AsyncGenerator[Reply, None]:
        try:
            reader, writer = await asyncio.open_unix_connection(
                self._path, limit=_REPLY_LIMIT
            )
        except OSError as error:
            raise NotListening(*error.args) from error
        try:
            writer.write(_encode_request(request))
            await writer.drain()
            async for line in reader:
                yield _decode(as_object(json.loads(line)))
        finally:
            writer.transport.abort()


_REPLY_LIMIT = 1 << 20
"""Bytes in one reply's line."""


class NotListening(OSError):
    """Nothing took the request at the socket's path."""


def _request(path: Path, request: dict[str, Any]) -> Iterator[Reply]:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.connect(str(path))
        connection.sendall(_encode_request(request))
    except OSError as error:
        connection.close()
        raise NotListening(*error.args) from error
    return _replies_on(connection)


def _encode_request(request: dict[str, Any]) -> bytes:
    return json.dumps(request).encode() + b"\n"


def _replies_on(connection: socket.socket) -> Iterator[Reply]:
    with connection, connection.makefile("r", encoding="utf-8") as replies:
        for line in replies:
            yield _decode(as_object(json.loads(line)))


@dataclass(frozen=True)
class NoJournal:
    """The process writes no journal files."""


RecordingReply = RecordingStarted | RecordingSaved | RecordingFailed | RecordingRefused
Reply = (
    RecordingReply
    | JournalSnapshot
    | NoJournal
    | ScreenReply
    | QueueReply
    | LiveUpdate
    | PanelPicture
    | RenewalReply
)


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
        case ScreenShown(screen=screen):
            raw = {"shown": screen}
        case ScreenRefused(detail=detail):
            raw = {"screen_refused": detail}
        case ScreenQueued(slot=slot, replaced=replaced):
            raw = {"queued": slot, "replaced": replaced}
        case ScreenUnqueued(slot=slot):
            raw = {"unqueued": slot}
        case RenewalStarted(renewable=renewable):
            raw = {"renewing": renewable}
        case RenewalRefused(detail=detail):
            raw = {"renewal_refused": detail}
        case PanelPicture(png=png):
            raw = {"picture": None if png is None else base64.b64encode(png).decode()}
        case LiveUpdate(raw=live):
            raw = {"live": live}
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
        case {"shown": str(screen)}:
            return ScreenShown(screen)
        case {"screen_refused": str(detail)}:
            return ScreenRefused(detail)
        case {"queued": str(slot), "replaced": str() | None as replaced}:
            return ScreenQueued(IdleSlot(slot), _slot_or_none(replaced))
        case {"unqueued": str() | None as slot}:
            return ScreenUnqueued(_slot_or_none(slot))
        case {"renewing": str(renewable)}:
            return RenewalStarted(Renewable(renewable))
        case {"renewal_refused": str(detail)}:
            return RenewalRefused(detail)
        case {"picture": None}:
            return PanelPicture(None)
        case {"picture": str(png)}:
            return PanelPicture(base64.b64decode(png, validate=True))
        case {"live": dict()}:
            return LiveUpdate(as_object(raw["live"]))
        case _:
            raise ValueError(f"malformed reply: {raw}")


def _slot_or_none(name: str | None) -> IdleSlot | None:
    return None if name is None else IdleSlot(name)
