"""Event fan-out: one dispatcher, any number of sinks.

A sink reacts to playback events: the application log, the webhook POSTer,
a now-playing display. Implement :class:`EventSink`; the dispatcher hands
every event to every sink and isolates one sink's failure from the rest.

``handle`` runs on the analysis loop thread and must not block: slow work
(network, device I/O) belongs on a worker the sink owns, started and
stopped with the sink.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ..models import State

log = logging.getLogger("record_keeper")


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

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def handle(self, event: Event, previous: Event | None) -> None:
        """React to one event; ``previous`` is the last event dispatched."""
        ...


class EventDispatcher:
    """Fans events out to sinks, chaining each to its predecessor."""

    def __init__(self, sinks: Sequence[EventSink]):
        self._sinks = list(sinks)
        self._previous: Event | None = None

    def start(self) -> None:
        for sink in self._sinks:
            sink.start()

    def stop(self) -> None:
        for sink in reversed(self._sinks):
            try:
                sink.stop()
            except Exception:
                log.exception("Event sink %s failed to stop", type(sink).__name__)

    def dispatch(self, event: Event) -> None:
        for sink in self._sinks:
            try:
                sink.handle(event, self._previous)
            except Exception:
                log.exception("Event sink %s failed", type(sink).__name__)
        self._previous = event


class LogSink:
    """Writes each transition to the application log."""

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def handle(self, event: Event, previous: Event | None) -> None:
        log.info("%s -> %s", event.previous_state.value, event.state.value)
