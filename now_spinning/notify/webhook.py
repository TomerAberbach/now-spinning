from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any

import httpx2

from .. import journal
from ..config import WebhookConfig
from ..files import stamp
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
from .sinks import STOP_DEADLINE_S, QueuedSink


@dataclass(frozen=True)
class _Delivery:
    event_type: str
    payload: dict[str, Any]


class WebhookSink(QueuedSink[_Delivery]):
    def __init__(
        self,
        config: WebhookConfig,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ):
        super().__init__(task="webhook")
        self._config = config
        self._client = open_client(timeout_s=config.timeout_s, transport=transport)
        self._previous_event: PlaybackEvent | None = None

    async def _process(self, item: _Delivery) -> None:
        if not await self._deliver(item):
            journal.write(
                entries.WebhookDropped(
                    event=item.event_type, attempts=self._config.max_attempts
                )
            )

    def _failed(self, item: _Delivery, error: Exception) -> None:
        # A refusal another attempt would not change, or anything unexpected.
        journal.write(entries.WebhookFailed.of(error, event=item.event_type))

    async def _deliver(self, delivery: _Delivery) -> bool:
        """False where every attempt failed in a way another attempt could mend."""
        delay = self._config.backoff_base_s
        for attempt in range(1, self._config.max_attempts + 1):
            if await self._post(delivery, attempt):
                return True
            if attempt < self._config.max_attempts:
                await asyncio.sleep(delay)
                delay *= 2
        return False

    async def _post(self, delivery: _Delivery, attempt: int) -> bool:
        """False where another attempt could mend the failure. A refusal it could
        not mend raises."""
        try:
            response = await self._client.post(
                str(self._config.url), json=delivery.payload
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as error:
            if not _transient(error.response.status_code):
                raise
            return False
        except httpx2.TransportError:
            return False
        journal.write(entries.WebhookPosted(event=delivery.event_type, attempt=attempt))
        return True

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        await super().stop(deadline_s=deadline_s)
        await self._client.aclose()

    async def handle(self, event: PlaybackEvent) -> None:
        self._enqueue(_Delivery(event.type, build_payload(event, self._previous_event)))
        self._previous_event = event


def _transient(status_code: int) -> bool:
    """A server error, a timeout or a rate limit. Any other 4xx refuses the
    payload itself."""
    return status_code >= 500 or status_code in (408, 429)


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
    match event:
        case TrackIdentified():
            body |= _now_playing_object(event.now_playing)
            if event.corrects:
                body["corrects"] = True
        case TrackEnded(side_ended=True):
            body["side_ended"] = True
        case PlaybackEnded():
            body |= _ending_object(event.ending)
        case _:
            pass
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
        "similarity": now_playing.similarity,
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
        case SideEnded(fact=fact, suggestion=suggestion):
            return {**_fact_field(fact), **_suggestion_field(suggestion)}
        case RecordEnded(fact=fact, suggestion=suggestion):
            return {
                "record_ended": True,
                **_fact_field(fact),
                **_suggestion_field(suggestion),
            }


def _fact_field(fact: Fact | None) -> dict[str, Any]:
    return {} if fact is None else {"fact": asdict(fact)}


def _suggestion_field(suggestion: SuggestedRelease | None) -> dict[str, Any]:
    return {} if suggestion is None else {"suggestion": _suggestion_object(suggestion)}


def _suggestion_object(suggestion: SuggestedRelease) -> dict[str, Any]:
    release = suggestion.release
    return {
        "artist": release.artist,
        "title": release.title,
        "discogs_release_id": release.discogs_id,
        "cover_image": release.cover_image,
        "shared": suggestion.shared,
    }
