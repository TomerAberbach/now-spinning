from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from contextlib import aclosing
from types import TracebackType
from typing import Any, Self

from ..control import ControlClient


class LiveFeed:
    """One watch of the running process, shared by every client, so the clients
    cost the process one connection however many there are."""

    def __init__(
        self,
        control: ControlClient,
        *,
        silence_s: float = 30.0,
        retry_s: float = 2.0,
        keep_alive_s: float = 15.0,
    ):
        """A process silent for ``silence_s`` has stopped answering, because it
        repeats its state more often than that."""
        self._control = control
        self._silence_s = silence_s
        self._retry_s = retry_s
        self._keep_alive_s = keep_alive_s
        self._live_state: dict[str, Any] | None = None
        self._changes: set[asyncio.Event] = set()
        self._watching: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        self._watching = asyncio.create_task(self._watch(), name="web-watch")
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        watching, self._watching = self._watching, None
        if watching is not None:
            watching.cancel()
            await asyncio.gather(watching, return_exceptions=True)

    async def _watch(self) -> None:
        while True:
            try:
                await self._follow()
            except (OSError, TimeoutError, ValueError):
                # The process is stopped, restarting, or of another version.
                pass
            self._become(None)
            await asyncio.sleep(self._retry_s)

    async def _follow(self) -> None:
        async with aclosing(self._control.watch()) as live_states:
            while True:
                async with asyncio.timeout(self._silence_s):
                    live_state = await anext(live_states, None)
                if live_state is None:
                    return
                self._become(live_state)

    def _become(self, live_state: dict[str, Any] | None) -> None:
        if live_state == self._live_state:
            return
        self._live_state = live_state
        for changed in self._changes:
            changed.set()

    async def events(self) -> AsyncGenerator[bytes, None]:
        """The state now, then at each change, as server-sent events. The state
        is null while the process cannot be reached. The state is repeated where
        it stays the same, so a client can tell a dead stream. A slow client
        misses the states between."""
        changed = asyncio.Event()
        self._changes.add(changed)
        try:
            yield self._event()
            while True:
                try:
                    async with asyncio.timeout(self._keep_alive_s):
                        await changed.wait()
                except TimeoutError:
                    # Repeated rather than sent as a comment, because a page
                    # sees no comment and counts on hearing something.
                    yield self._event()
                    continue
                changed.clear()
                yield self._event()
        finally:
            self._changes.discard(changed)

    def _event(self) -> bytes:
        return f"data: {json.dumps(self._live_state)}\n\n".encode()
