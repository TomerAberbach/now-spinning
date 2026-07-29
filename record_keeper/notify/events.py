"""Event fan-out: one dispatcher, any number of sinks.

A sink reacts to playback events: the webhook POSTer, a now-playing display.
Implement :class:`EventSink`; the dispatcher hands every event to every sink
and isolates one sink's failure from the rest.

``handle`` is awaited on the analysis loop and must not block it: slow work
(network, device I/O) belongs on a task or a thread the sink owns, started
and stopped with the sink.

The dispatcher journals every event itself, so nothing needs a sink to see
what went out (see docs/journal.md).
"""

from __future__ import annotations

import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .. import journal
from ..journal import records
from ..models import State


@dataclass(frozen=True)
class Event:
    """One playback state change, as sinks receive it."""

    state: State  # the state entered
    previous_state: State
    occurred_at: datetime  # wall-clock (UTC)
    # JSON-ready track context (artist, track_title, play_offset_ms, ...);
    # only a playing event carries one.
    now_playing: dict | None = None


class EventSink(Protocol):
    """A destination for playback events."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def handle(self, event: Event, previous: Event | None) -> None:
        """React to one event; ``previous`` is the last event dispatched."""
        ...


class EventDispatcher:
    """Fans events out to sinks, chaining each to its predecessor."""

    def __init__(self, sinks: Sequence[EventSink]):
        self._sinks = list(sinks)
        self._previous: Event | None = None

    async def start(self) -> None:
        # Isolated like handle() and stop(): a sink that cannot open its device
        # is one output missing, not a reason for the session not to run. Left
        # to propagate, a panel that fails to initialize takes the process down
        # before the loop starts, and the service manager restarts it into the
        # same failure for as long as the hardware stays broken.
        for sink in self._sinks:
            try:
                await sink.start()
            except Exception as error:
                self._failed(sink, "start", error)

    async def stop(self) -> None:
        for sink in reversed(self._sinks):
            try:
                await sink.stop()
            except Exception as error:
                self._failed(sink, "stop", error)

    async def dispatch(self, event: Event) -> None:
        journal.write(
            records.EventDispatched(
                state=event.state.value,
                previous_state=event.previous_state.value,
                at=event.occurred_at.isoformat(),
                now_playing=event.now_playing,
            )
        )
        for sink in self._sinks:
            try:
                await sink.handle(event, self._previous)
            except Exception as error:
                self._failed(sink, "handle", error)
        self._previous = event

    @staticmethod
    def _failed(sink: EventSink, phase: str, error: Exception) -> None:
        journal.write(
            records.SinkFailed(
                sink=type(sink).__name__,
                phase=phase,
                error=repr(error),
                traceback=traceback.format_exc(),
            )
        )
