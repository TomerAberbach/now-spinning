from __future__ import annotations

from ..live_state import LiveObserver
from ..playback import PlaybackEvent
from .sinks import EventSink


class LiveSink(EventSink):
    def __init__(self, live_observer: LiveObserver):
        self._live_observer = live_observer

    async def handle(self, event: PlaybackEvent) -> None:
        self._live_observer.play(event)
