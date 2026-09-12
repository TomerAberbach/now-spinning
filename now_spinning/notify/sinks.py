"""Event fan-out: one dispatcher, any number of sinks.

A sink reacts to playback events: the webhook POSTer, a now-playing display.
Implement :class:`EventSink`. The dispatcher hands every event to every sink
and isolates one sink's failure from the rest.

The events themselves are :mod:`now_spinning.playback`'s vocabulary: what
happened to the record, not what the level detector measured.

``handle`` is awaited on the analysis loop and must not block it: slow work
(network, device I/O) belongs on a task or a thread the sink owns, started
and stopped with the sink.

The dispatcher journals every event itself, so the journal contains what went
out even with no sink attached (see docs/journal.md).

Events go out in the order they were handed in. An ending that is worth
filling in (see :mod:`now_spinning.notify.endings`) is filled in on a task,
and whatever is handed in behind it waits in a queue until it has gone out,
so the sinks hear the ending before the needle drop that follows it while
the caller waits for neither.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Sequence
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

# How long the sinks are given, together, to finish what they had in flight
# when the session closes. One budget rather than one per sink, because the
# service manager's stop timeout is one number and what it bounds is the
# whole shutdown.
STOP_DEADLINE_S = 30.0


class EventSink(ABC):
    """A destination for playback events.

    ``start`` and ``stop`` default to doing nothing, because a sink that owns
    nothing — no task, no device, no connection — has nothing to open or
    close, and every one of those was writing the same empty pair.
    """

    async def start(self) -> None:  # noqa: B027
        """Open whatever this sink delivers through.

        Raise where it cannot be opened: the dispatcher then leaves this sink
        out rather than handing it events it has nothing to deliver through.
        """

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:  # noqa: B027
        """Close it, finishing what it had in flight within ``deadline_s``.

        A sink whose work outlasts the deadline abandons it rather than
        holding the shutdown, which the service manager would end anyway.
        """

    @abstractmethod
    async def handle(self, event: PlaybackEvent) -> None:
        """React to one event.

        One event, and nothing about the ones before it: a sink that wants
        its predecessor remembers it, which is what both of them ended up
        doing anyway.
        """
        ...


class Enricher(ABC):
    """Whatever fills an ending in on its way out.

    Declared here rather than beside its implementation so the dispatcher
    depends on nothing that reads a sink's files.
    """

    @abstractmethod
    def applies_to(self, event: PlaybackEnded) -> bool:
        """Whether this ending has anything to be filled in."""
        ...

    @abstractmethod
    async def enrich(self, event: PlaybackEnded) -> PlaybackEnded:
        """The ending with what it is worth filled in."""
        ...


class EventDispatcher(EventOutlet):
    """Fans events out to sinks, isolating each from the others' failures."""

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
        # The sinks that opened, in the order they did, so the exit closes
        # those and only those. A sink whose start raised owns nothing to
        # release, and asking it to close something it never opened is how a
        # failure to initialize becomes a second failure on the way out.
        self._opened: list[EventSink] = []
        # What is waiting to go out, in order: an event, or the task filling
        # an ending in. Non-empty only while an ending is being filled in.
        self._queue: deque[PlaybackEvent | asyncio.Task[PlaybackEnded]] = deque()
        self._draining: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        # Isolated like handle() and the exit: a sink that cannot open its
        # device is one output missing, not a reason for the session not to
        # run. Left to propagate, a panel that fails to initialize takes the
        # process down before the loop starts, and the service manager
        # restarts it into the same failure for as long as the hardware stays
        # broken.
        for sink in list(self._sinks):
            try:
                await sink.start()
            except Exception as error:
                self._failed(sink, "start", error)
                # It has nothing to deliver through, so nothing is delivered
                # to it: an event handed to it anyway would queue behind a
                # worker that never started.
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
        # Together, under one deadline: one after another, each with a grace
        # of its own, adds up to a shutdown nobody budgeted for.
        opened, self._opened = self._opened, []
        await asyncio.gather(*(self._stop(sink) for sink in opened))

    async def _stop(self, sink: EventSink) -> None:
        try:
            await sink.stop(deadline_s=self._stop_deadline_s)
        except Exception as error:
            self._failed(sink, "stop", error)

    async def dispatch(self, event: PlaybackEvent) -> None:
        enrich = self._enrich
        if (
            enrich is not None
            and isinstance(event, PlaybackEnded)
            and enrich.applies_to(event)
        ):
            filling_in = asyncio.ensure_future(enrich.enrich(event))
            filling_in.set_name("ending")
            self._enqueue(filling_in)
            return
        if self._queue:
            # An ending ahead of it is still being filled in. It goes out
            # once that has, so the sinks hear the two in order.
            self._enqueue(event)
            return
        await self._deliver(event)

    async def drain(self) -> None:
        """Wait until every event handed in has gone out."""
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
        identified = event if isinstance(event, TrackIdentified) else None
        now_playing = identified.now_playing if identified else None
        ending = event.ending if isinstance(event, PlaybackEnded) else None
        journal.write(
            entries.EventDispatched(
                event=event.type,
                at=event.occurred_at.isoformat(),
                track_position=now_playing.track.position if now_playing else None,
                track_title=now_playing.track.title if now_playing else None,
                side_ended=event.side_ended if isinstance(event, TrackEnded) else None,
                corrects=identified.corrects if identified else None,
                **_ending_fields(ending),
            )
        )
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


def _ending_fields(ending: Ending | None) -> dict[str, Any]:
    """What a playback ending carried, as the journal entry's fields."""
    match ending:
        case None:
            return {}
        case Lifted():
            return {"record_ended": False}
        case SideEnded(fact=fact):
            return {"record_ended": False, "fact_shape": fact.shape if fact else None}
        case RecordEnded(fact=fact, play_next=play_next):
            return {
                "record_ended": True,
                "play_next_release_id": (
                    play_next.release.discogs_id if play_next else None
                ),
                "fact_shape": fact.shape if fact else None,
            }
