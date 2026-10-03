from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any

import httpx2

from .. import journal
from ..config import WebhookConfig
from ..history.files import stamp
from ..http import open_client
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
    SuggestedRelease,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
)
from .sinks import STOP_DEADLINE_S, EventSink


@dataclass(frozen=True)
class _Delivery:
    event_type: str
    payload: dict[str, Any]


class WebhookSink(EventSink):
    def __init__(
        self,
        config: WebhookConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        self._config = config
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)
        self._queue: asyncio.Queue[_Delivery] = asyncio.Queue()
        self._worker: asyncio.Task[None] | None = None
        self._previous_event: PlaybackEvent | None = None

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._worker = asyncio.create_task(self._run(), name="webhook-notifier")

    async def _run(self) -> None:
        while True:
            delivery = await self._queue.get()
            try:
                if not await self._deliver(delivery):
                    journal.write(
                        entries.WebhookDropped(
                            event=delivery.event_type,
                            attempts=self._config.max_retries,
                        )
                    )
            except Exception as error:
                # A retry answers a transport error alone. Anything else
                # costs the one event, never the worker.
                journal.write(
                    entries.WebhookFailed.of(error, event=delivery.event_type)
                )
            finally:
                self._queue.task_done()

    async def _deliver(self, delivery: _Delivery) -> bool:
        url = str(self._config.url)
        delay = self._config.backoff_base_s
        for attempt in range(1, self._config.max_retries + 1):
            try:
                response = await self._client.post(url, json=delivery.payload)
                response.raise_for_status()
                journal.write(
                    entries.WebhookPosted(event=delivery.event_type, attempt=attempt)
                )
                return True
            except httpx2.HTTPError:
                if attempt >= self._config.max_retries:
                    return False
                await asyncio.sleep(delay)
                delay *= 2
        return False

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        if self._worker is not None:
            # join() alone would wait out a retry's whole backoff.
            try:
                await asyncio.wait_for(self._queue.join(), deadline_s)
            except TimeoutError:
                pass
        if self._worker is not None:
            self._worker.cancel()
            await asyncio.gather(self._worker, return_exceptions=True)
            self._worker = None
        await self._client.aclose()

    async def handle(self, event: PlaybackEvent) -> None:
        self._queue.put_nowait(
            _Delivery(event.type, build_payload(event, self._previous_event))
        )
        self._previous_event = event


def build_payload(
    event: PlaybackEvent, previous_event: PlaybackEvent | None
) -> dict[str, Any]:
    return {
        "event": _event_object(event),
        "previous_event": (
            _event_object(previous_event) if previous_event is not None else None
        ),
        "occurred_at": stamp(event.occurred_at),
    }


def _event_object(event: PlaybackEvent) -> dict[str, Any]:
    body: dict[str, Any] = {"type": event.type}
    if isinstance(event, TrackIdentified):
        body |= _now_playing_object(event.now_playing)
        if event.corrects:
            body["corrects"] = True
    if isinstance(event, TrackEnded) and event.side_ended:
        body["side_ended"] = True
    if isinstance(event, PlaybackEnded):
        body |= _ending_object(event.ending)
    return body


def _now_playing_object(now_playing: NowPlayingSnapshot) -> dict[str, Any]:
    release, track = now_playing.release, now_playing.track
    next_track = now_playing.next_track
    return {
        "artist": release.artist,
        "release_title": release.title,
        "discogs_release_id": release.discogs_id,
        **_track_object(track),
        "play_offset_ms": now_playing.play_offset_ms,
        "fingerprint_id": now_playing.fingerprint_id,
        "match_similarity": now_playing.match_similarity,
        "settled": now_playing.settled,
        "cover_image": release.cover_image,
        "next_track": None if next_track is None else _track_object(next_track),
    }


def _track_object(track: TrackInfo) -> dict[str, Any]:
    return {
        "side": track.side,
        "track_position": track.position,
        "track_index": track.index,
        "track_title": track.title,
        "duration_ms": track.duration_ms,
    }


def _ending_object(ending: Ending) -> dict[str, Any]:
    match ending:
        case Lifted():
            return {}
        case SideEnded(fact=fact):
            return _fact_field(fact)
        case RecordEnded(fact=fact, suggestion=suggestion):
            body: dict[str, Any] = {"record_ended": True, **_fact_field(fact)}
            if suggestion is not None:
                body["suggestion"] = _suggestion_object(suggestion)
            return body


def _fact_field(fact: Fact | None) -> dict[str, Any]:
    return {} if fact is None else {"fact": asdict(fact)}


def _suggestion_object(suggestion: SuggestedRelease) -> dict[str, Any]:
    release = suggestion.release
    return {
        "artist": release.artist,
        "title": release.title,
        "discogs_release_id": release.discogs_id,
        "cover_image": release.cover_image,
        "shared": suggestion.shared,
    }
