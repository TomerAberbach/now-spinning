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
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, Self, TypeVar

from . import journal
from .audio.recorder import (
    Recorder,
    RecordingFailed,
    RecordingRefused,
    RecordingSaved,
    RecordingStarted,
)
from .files import as_array, as_object
from .idle_slot import IdleSlot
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
            if await is_listening(self._path):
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
        screens = self._screens
        match _parsed(request):
            case None:
                journal.write(entries.ControlRequestMalformed())
                yield RequestMalformed(
                    'send one line of {"record_s": <seconds>}, {"snapshot": true}, '
                    '{"next_screen": true}, {"set_screen": <slot>}, '
                    '{"queue_screen": <slot>}, {"unqueue_screen": true}, '
                    '{"watch": true}, {"picture": true} or {"renew": <cache>}'
                )
            case _Record(record_s=record_s):
                async for reply in self._recording(record_s):
                    yield reply
            case _Renew(renewable=renewable):
                yield self._renewals.request(renewable)
            case _Plain.SNAPSHOT:
                snapshot = await to_thread(journal.snapshot)
                yield NoJournal() if snapshot is None else snapshot
            case _Plain.WATCH:
                if self._closing:
                    return
                # A watch ends only with its client, so it would use up the grace.
                _keep_while_running(self._watching)
                async with contextlib.aclosing(
                    self._live_observer.watch()
                ) as live_states:
                    async for live_state in live_states:
                        yield LiveUpdate(encoded(live_state))
            case _ if screens is None:
                yield ScreenRefused("the e-ink panel is off")
            case _Plain.PICTURE:
                yield await screens.picture()
            case _Plain.NEXT_SCREEN:
                yield await screens.next_screen()
            case _Plain.UNQUEUE_SCREEN:
                yield screens.unqueue_screen()
            case _SetScreen(slot=slot):
                yield await screens.set_screen(slot)
            case _QueueScreen(slot=slot):
                yield screens.queue_screen(slot)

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


async def is_listening(path: Path) -> bool:
    try:
        _, writer = await asyncio.open_unix_connection(path)
    except OSError:
        return False
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()
    return True


class _Plain(StrEnum):
    """A request with no value, by its key."""

    SNAPSHOT = "snapshot"
    WATCH = "watch"
    PICTURE = "picture"
    NEXT_SCREEN = "next_screen"
    UNQUEUE_SCREEN = "unqueue_screen"


@dataclass(frozen=True)
class _Record:
    record_s: float


@dataclass(frozen=True)
class _Renew:
    renewable: Renewable


@dataclass(frozen=True)
class _SetScreen:
    slot: IdleSlot


@dataclass(frozen=True)
class _QueueScreen:
    slot: IdleSlot


_Request = _Plain | _Record | _Renew | _SetScreen | _QueueScreen


def _parsed(line: bytes) -> _Request | None:
    """The request ``line`` holds, or None where it holds none."""
    try:
        raw = as_object(json.loads(line))
        for plain in _Plain:
            if raw.get(plain) is True:
                return plain
        match raw:
            case {"record_s": int() | float() as record_s} if not isinstance(
                record_s, bool
            ):
                return _Record(float(record_s))
            case {"renew": name}:
                return _Renew(Renewable(name))
            case {"set_screen": name}:
                return _SetScreen(IdleSlot(name))
            case {"queue_screen": name}:
                return _QueueScreen(IdleSlot(name))
            case _:
                return None
    except (ValueError, OverflowError, RecursionError):
        return None


_REQUEST_GRACE_S = 5.0
"""How long a connection may wait before sending its request, so one that
sends nothing cannot hold the server open at exit."""


_Kind = TypeVar("_Kind")


class ControlClient:
    """Asks a running process over its socket from a loop. Cancelling a call
    closes its connection."""

    def __init__(self, path: Path):
        self._path = path

    def record(self, record_s: float) -> AsyncGenerator[RecordingReply, None]:
        """When the recording starts, and when it is saved."""
        return self._replies(
            {"record_s": record_s},
            RecordingStarted,
            RecordingSaved,
            RecordingFailed,
            RecordingRefused,
        )

    async def snapshot(self) -> JournalSnapshot | NoJournal:
        return await self._reply({"snapshot": True}, JournalSnapshot, NoJournal)

    async def watch(self) -> AsyncGenerator[dict[str, Any], None]:
        """The state now and at each change, until the process stops."""
        async with contextlib.aclosing(
            self._replies({"watch": True}, LiveUpdate)
        ) as updates:
            async for update in updates:
                yield update.raw

    async def next_screen(self) -> ScreenReply:
        return await self._reply({"next_screen": True}, ScreenShown, ScreenRefused)

    async def set_screen(self, slot: IdleSlot) -> ScreenReply:
        return await self._reply({"set_screen": slot}, ScreenShown, ScreenRefused)

    async def queue_screen(self, slot: IdleSlot) -> QueueReply:
        return await self._reply(
            {"queue_screen": slot}, ScreenQueued, ScreenUnqueued, ScreenRefused
        )

    async def unqueue_screen(self) -> QueueReply:
        return await self._reply(
            {"unqueue_screen": True}, ScreenQueued, ScreenUnqueued, ScreenRefused
        )

    async def renew(self, renewable: Renewable) -> RenewalReply:
        return await self._reply({"renew": renewable}, RenewalStarted, RenewalRefused)

    async def picture(self) -> PanelPicture | ScreenRefused:
        return await self._reply({"picture": True}, PanelPicture, ScreenRefused)

    async def _reply(self, request: dict[str, Any], *kinds: type[_Kind]) -> _Kind:
        async with contextlib.aclosing(self._replies(request, *kinds)) as replies:
            async for reply in replies:
                return reply
        raise ValueError("the process closed the connection without a reply")

    async def _replies(
        self, request: dict[str, Any], *kinds: type[_Kind]
    ) -> AsyncGenerator[_Kind, None]:
        """Raises RequestNotUnderstood for a request the process calls malformed,
        and ValueError for a reply of none of ``kinds``."""
        try:
            reader, writer = await asyncio.open_unix_connection(
                self._path, limit=_REPLY_LIMIT
            )
        except OSError as error:
            raise NotListening(*error.args) from error
        try:
            writer.write(json.dumps(request).encode() + b"\n")
            await writer.drain()
            async for line in reader:
                reply = _decode(as_object(json.loads(line)))
                if isinstance(reply, RequestMalformed):
                    raise RequestNotUnderstood(reply.detail)
                if not isinstance(reply, kinds):
                    raise ValueError(f"not a reply to {request}: {reply}")
                yield reply
        finally:
            writer.transport.abort()


_REPLY_LIMIT = 1 << 28
"""Bytes in one reply's line. A snapshot's line is a whole journal, about 1 MB
an hour of playing, and an idle process goes on adding to one for weeks."""


class NotListening(OSError):
    """Nothing took the request at the socket's path."""


class RequestNotUnderstood(ValueError):
    """The process runs another version, which has no such request."""


@dataclass(frozen=True)
class NoJournal:
    """The process writes no journal files."""


@dataclass(frozen=True)
class RequestMalformed:
    detail: str
    """What the process takes instead."""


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
    | RequestMalformed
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
        case RequestMalformed(detail=detail):
            raw = {"malformed": detail}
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
        case {"malformed": str(detail)}:
            return RequestMalformed(detail)
        case {"live": dict()}:
            return LiveUpdate(as_object(raw["live"]))
        case _:
            raise ValueError(f"malformed reply: {raw}")


def _slot_or_none(name: str | None) -> IdleSlot | None:
    return None if name is None else IdleSlot(name)
