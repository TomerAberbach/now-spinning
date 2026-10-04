from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self

from .. import journal
from ..history.files import stamp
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

STOP_DEADLINE_S = 30.0
"""One budget for every sink together, because the service manager's stop timeout is one
number and what it bounds is the whole shutdown."""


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


@dataclass(frozen=True)
class _Enriching:
    """An ending being filled in, and the event it goes out as where the
    fill-in fails."""

    task: asyncio.Task[PlaybackEnded]
    event: PlaybackEnded


class EventDispatcher(EventOutlet):
    def __init__(
        self,
        sinks: Sequence[EventSink],
        *,
        enricher: Enricher | None = None,
        stop_deadline_s: float = STOP_DEADLINE_S,
    ):
        self._sinks = list(sinks)
        self._enricher = enricher
        self._stop_deadline_s = stop_deadline_s
        self._opened: list[EventSink] = []
        self._queue: deque[PlaybackEvent | _Enriching] = deque()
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
        # The drain and the sinks' stop share the one budget, and the sinks
        # are stopped whatever the drain did.
        loop = asyncio.get_running_loop()
        started = loop.time()
        try:
            await asyncio.wait_for(self.drain(), self._stop_deadline_s)
        except TimeoutError:
            journal.write(
                entries.WorkTimedOut(work="dispatch", waited_s=self._stop_deadline_s)
            )
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="dispatch"))
        finally:
            remaining = max(0.0, self._stop_deadline_s - (loop.time() - started))
            opened, self._opened = self._opened, []
            await asyncio.gather(*(self._stop(sink, remaining) for sink in opened))

    async def drain(self) -> None:
        draining = self._draining
        if draining is not None:
            await draining

    async def _stop(self, sink: EventSink, deadline_s: float) -> None:
        try:
            await sink.stop(deadline_s=deadline_s)
        except Exception as error:
            self._failed(sink, "stop", error)

    async def dispatch(self, event: PlaybackEvent) -> None:
        enrichment = self._enrichment(event)
        if enrichment is not None:
            assert isinstance(event, PlaybackEnded)
            task = asyncio.create_task(enrichment, name="ending")
            self._enqueue(_Enriching(task, event))
            return
        # The queue is empty from the moment the drain pops its last item
        # until that item is delivered, so the drain task is the guard.
        if self._draining is not None:
            self._enqueue(event)
            return
        await self._deliver(event)

    def _enrichment(
        self, event: PlaybackEvent
    ) -> Coroutine[Any, Any, PlaybackEnded] | None:
        if self._enricher is None or not isinstance(event, PlaybackEnded):
            return None
        return self._enricher.enrich(event)

    def _enqueue(self, queued: PlaybackEvent | _Enriching) -> None:
        self._queue.append(queued)
        if self._draining is None:
            self._draining = asyncio.create_task(self._drain(), name="dispatch")

    async def _drain(self) -> None:
        try:
            while self._queue:
                queued = self._queue.popleft()
                event = (
                    await self._enriched(queued)
                    if isinstance(queued, _Enriching)
                    else queued
                )
                await self._deliver(event)
        finally:
            self._draining = None

    @staticmethod
    async def _enriched(enriching: _Enriching) -> PlaybackEnded:
        try:
            return await enriching.task
        except Exception as error:
            journal.write(entries.WorkFailed.of(error, work="ending"))
            return enriching.event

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
    at = stamp(event.occurred_at)
    match event:
        case TrackIdentified(now_playing=now_playing, corrects=corrects):
            return entries.EventTrackIdentified(
                at=at,
                track_position=now_playing.track.position,
                track_title=now_playing.track.title,
                corrects=corrects,
            )
        case TrackEnded(side_ended=side_ended):
            return entries.EventTrackEnded(at=at, side_ended=side_ended)
        case PlaybackEnded(ending=ending):
            return _ending_dispatched(at, ending)
        case _:
            return entries.EventDispatched(event=event.type, at=at)


def _ending_dispatched(at: str, ending: Ending) -> entries.EventPlaybackEnded:
    match ending:
        case Lifted():
            return entries.EventPlaybackEnded(at=at, record_ended=False)
        case SideEnded(fact=fact):
            return entries.EventPlaybackEnded(
                at=at, record_ended=False, fact_shape=fact.shape if fact else None
            )
        case RecordEnded(fact=fact, suggestion=suggestion):
            return entries.EventPlaybackEnded(
                at=at,
                record_ended=True,
                suggestion_release_id=(
                    suggestion.release.discogs_id if suggestion else None
                ),
                fact_shape=fact.shape if fact else None,
            )
