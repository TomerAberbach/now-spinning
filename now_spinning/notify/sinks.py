from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Coroutine, Sequence
from types import TracebackType
from typing import Any, Self

from .. import journal
from ..journal import entries
from ..playback import (
    Ending,
    EventOutlet,
    Lifted,
    PlaybackEnded,
    PlaybackEvent,
    RecordEnded,
    SideEnded,
    TrackEnded,
    TrackIdentified,
)

# One budget for every sink together, because the service manager's stop
# timeout is one number and what it bounds is the whole shutdown.
STOP_DEADLINE_S = 30.0


class EventSink(ABC):
    async def start(self) -> None:  # noqa: B027
        """Raise where the sink cannot be opened. It then receives no events."""

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:  # noqa: B027
        """Finish what is in flight within ``deadline_s`` and abandon the rest."""

    @abstractmethod
    async def handle(self, event: PlaybackEvent) -> None:
        """Must not block the loop. Slow work goes on a task or thread the sink
        owns."""


class Enricher(ABC):
    @abstractmethod
    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded] | None:
        """The coroutine that fills the ending in, or None where it goes out as
        it is."""


class EventDispatcher(EventOutlet):
    def __init__(
        self,
        sinks: Sequence[EventSink],
        *,
        enrich: Enricher | None = None,
        stop_deadline_s: float = STOP_DEADLINE_S,
    ):
        self._sinks = list(sinks)
        self._enrich = enrich
        self._stop_deadline_s = stop_deadline_s
        self._opened: list[EventSink] = []
        self._queue: deque[PlaybackEvent | asyncio.Task[PlaybackEnded]] = deque()
        self._draining: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        for sink in list(self._sinks):
            try:
                await sink.start()
            except Exception as error:
                self._failed(sink, "start", error)
                self._sinks.remove(sink)
            else:
                self._opened.append(sink)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.drain()
        opened, self._opened = self._opened, []
        await asyncio.gather(*(self._stop(sink) for sink in opened))

    async def _stop(self, sink: EventSink) -> None:
        try:
            await sink.stop(deadline_s=self._stop_deadline_s)
        except Exception as error:
            self._failed(sink, "stop", error)

    async def dispatch(self, event: PlaybackEvent) -> None:
        filling_in = self._filling_in(event)
        if filling_in is not None:
            self._enqueue(asyncio.create_task(filling_in, name="ending"))
            return
        if self._queue:
            self._enqueue(event)
            return
        await self._deliver(event)

    def _filling_in(
        self, event: PlaybackEvent
    ) -> Coroutine[Any, Any, PlaybackEnded] | None:
        if self._enrich is None or not isinstance(event, PlaybackEnded):
            return None
        return self._enrich.enrich(event)

    async def drain(self) -> None:
        draining = self._draining
        if draining is not None:
            await draining

    def _enqueue(self, item: PlaybackEvent | asyncio.Task[PlaybackEnded]) -> None:
        self._queue.append(item)
        if self._draining is None:
            self._draining = asyncio.create_task(self._drain(), name="dispatch")

    async def _drain(self) -> None:
        try:
            while self._queue:
                item = self._queue.popleft()
                event = await item if isinstance(item, asyncio.Task) else item
                await self._deliver(event)
        finally:
            self._draining = None

    async def _deliver(self, event: PlaybackEvent) -> None:
        journal.write(_dispatched(event))
        for sink in self._sinks:
            try:
                await sink.handle(event)
            except Exception as error:
                self._failed(sink, "handle", error)

    @staticmethod
    def _failed(sink: EventSink, phase: str, error: Exception) -> None:
        journal.write(
            entries.SinkFailed.of(error, sink=type(sink).__name__, phase=phase)
        )


def _dispatched(event: PlaybackEvent) -> entries.Entry:
    at = event.occurred_at.isoformat()
    match event:
        case TrackIdentified(now_playing=now_playing, corrects=corrects):
            return entries.TrackIdentifiedDispatched(
                at=at,
                track_position=now_playing.track.position,
                track_title=now_playing.track.title,
                corrects=corrects,
            )
        case TrackEnded(side_ended=side_ended):
            return entries.TrackEndedDispatched(at=at, side_ended=side_ended)
        case PlaybackEnded(ending=ending):
            return _ending_dispatched(at, ending)
        case _:
            return entries.EventDispatched(event=event.type, at=at)


def _ending_dispatched(at: str, ending: Ending) -> entries.PlaybackEndedDispatched:
    match ending:
        case Lifted():
            return entries.PlaybackEndedDispatched(at=at, record_ended=False)
        case SideEnded(fact=fact):
            return entries.PlaybackEndedDispatched(
                at=at, record_ended=False, fact_shape=fact.shape if fact else None
            )
        case RecordEnded(fact=fact, play_next=play_next):
            return entries.PlaybackEndedDispatched(
                at=at,
                record_ended=True,
                play_next_release_id=(
                    play_next.release.discogs_id if play_next else None
                ),
                fact_shape=fact.shape if fact else None,
            )
