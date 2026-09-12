"""Webhook delivery: build the payload and POST it away from the analysis loop.

An :class:`~now_spinning.notify.sinks.EventSink` whose background task
delivers events with exponential backoff, so a flaky network or slow
webhook never stalls the audio/analysis loop. Payload shape: an ``event``
object (``type`` plus, for ``track_identified``, the track context spread
inline, and for a ``playback_ended`` that finished a record, what to play
next), the previously dispatched ``previous_event``, and ``occurred_at``.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any

import httpx2

from .. import journal
from ..config import WebhookConfig
from ..http import OwnedClient
from ..journal import entries
from ..playback import (
    Ending,
    Fact,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    RecordEnded,
    SideEnded,
    Suggested,
    TrackEnded,
    TrackIdentified,
)
from .sinks import STOP_DEADLINE_S, EventSink


def _event_object(event: PlaybackEvent) -> dict[str, Any]:
    body: dict[str, Any] = {"type": event.type}
    if isinstance(event, TrackIdentified):
        body |= _now_playing_object(event.now_playing)
        if event.corrects:
            # This is a different track than the track_started before it, at a
            # start time in the past: a segue, or an arbitration that came back
            # late.
            body["corrects"] = True
    if isinstance(event, TrackEnded) and event.side_ended:
        body["side_ended"] = True
    if isinstance(event, PlaybackEnded):
        body |= _ending_object(event.ending)
    return body


def _now_playing_object(now_playing: NowPlayingSnapshot) -> dict[str, Any]:
    """The track context flattened to the wire, in the documented shape."""
    release, track, nxt = now_playing.release, now_playing.track, now_playing.next_track
    return {
        "artist": release.artist,
        "release_title": release.title,
        "discogs_release_id": release.discogs_id,
        "side": track.side,
        "track_position": track.position,
        "track_index": track.index,
        "track_title": track.title,
        "play_offset_ms": now_playing.play_offset_ms,
        "duration_ms": track.duration_ms,
        "fingerprint_id": now_playing.fingerprint_id,
        "match_similarity": now_playing.match_similarity,
        "cover_image": release.cover_image,
        "next_track": (
            None
            if nxt is None
            else {
                "side": nxt.side,
                "track_position": nxt.position,
                "track_index": nxt.index,
                "track_title": nxt.title,
                "duration_ms": nxt.duration_ms,
            }
        ),
    }


def _play_next_object(play_next: Suggested) -> dict[str, Any]:
    release = play_next.release
    return {
        "artist": release.artist,
        "title": release.title,
        "discogs_release_id": release.discogs_id,
        "cover_image": release.cover_image,
        "shared": play_next.shared,
    }


def _ending_object(ending: Ending) -> dict[str, Any]:
    """A playback ending flattened to the wire: flags and optional objects."""
    match ending:
        case Lifted():
            return {}
        case SideEnded(fact=fact):
            return _fact_field(fact)
        case RecordEnded(fact=fact, play_next=play_next):
            # The whole record is over rather than a side, so this ending is
            # the one a receiver counts as a record played and not a flip.
            body: dict[str, Any] = {"record_ended": True, **_fact_field(fact)}
            if play_next is not None:
                body["play_next"] = _play_next_object(play_next)
            return body


def _fact_field(fact: Fact | None) -> dict[str, Any]:
    """One sentence about the record, on any side ending: unlike play_next,
    a side about to be flipped is the one with most to say."""
    return {} if fact is None else {"fact": asdict(fact)}


def build_payload(
    event: PlaybackEvent, previous: PlaybackEvent | None
) -> dict[str, Any]:
    """Assemble the JSON body for one event."""
    return {
        "event": _event_object(event),
        "previous_event": _event_object(previous) if previous is not None else None,
        "occurred_at": event.occurred_at.isoformat().replace("+00:00", "Z"),
    }


@dataclass(frozen=True)
class _Delivery:
    """A body waiting to go out, and what it is about.

    The kind is stored beside the payload rather than being read back out of
    it: it is known when the body is built, and a journal record about a
    delivery that failed should not depend on parsing the thing that failed.
    """

    event: str
    payload: dict[str, Any]


class WebhookSink(EventSink):
    """Background, retrying webhook poster.

    Built only for an enabled config, which is the one guaranteed to contain
    a ``url``; a disabled webhook is absent from the dispatcher rather than
    present and silent.
    """

    def __init__(
        self, config: WebhookConfig, *, client: httpx2.AsyncClient | None = None
    ):
        self._config = config
        self._http = OwnedClient.own_or_borrow(client, timeout_s=config.timeout_s)
        self._queue: asyncio.Queue[_Delivery] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        # The payload names the event before this one, so the sink that wants
        # it is the one that keeps it.
        self._previous: PlaybackEvent | None = None

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._worker = asyncio.create_task(self._run(), name="webhook-notifier")

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        # Give the worker a bounded grace period to flush queued payloads
        # before cancelling it. queue.join() cannot time out and would wait
        # out the full backoff, so wait on it with a deadline instead.
        if self._worker is not None:
            try:
                await asyncio.wait_for(self._queue.join(), deadline_s)
            except TimeoutError:
                pass
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None
        await self._http.aclose()

    async def handle(self, event: PlaybackEvent) -> None:
        """Queue an event for delivery, without waiting for it to go out."""
        self._queue.put_nowait(
            _Delivery(event.type, build_payload(event, self._previous))
        )
        self._previous = event

    async def _run(self) -> None:
        while True:
            delivery = await self._queue.get()
            try:
                if not await self._deliver(delivery):
                    journal.write(
                        entries.WebhookDropped(
                            event=delivery.event,
                            attempts=self._config.max_retries,
                        )
                    )
            finally:
                self._queue.task_done()

    async def _deliver(self, delivery: _Delivery) -> bool:
        """POST with exponential backoff; give up after ``max_retries``."""
        url = str(self._config.url)
        delay = self._config.backoff_base_s
        for attempt in range(1, self._config.max_retries + 1):
            try:
                response = await self._http.client.post(url, json=delivery.payload)
                response.raise_for_status()
                journal.write(
                    entries.WebhookPosted(event=delivery.event, attempt=attempt)
                )
                return True
            except httpx2.HTTPError:
                if attempt >= self._config.max_retries:
                    return False
                # Exponential backoff. Cancelling the worker interrupts it,
                # so a shutdown never waits out a retry schedule.
                await asyncio.sleep(delay)
                delay *= 2
        return False
