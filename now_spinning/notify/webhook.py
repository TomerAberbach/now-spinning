from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from typing import Any

import httpx2

from .. import journal
from ..clock import utc_now
from ..config import WebhookConfig
from ..files import stamp
from ..http import open_client, retry_after_s, transient
from ..journal import entries
from ..playback import (
    Ending,
    Fact,
    Lifted,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlayedOut,
    RecordEnded,
    SuggestedRelease,
    TrackEnded,
    TrackIdentified,
)
from .sinks import STOP_DEADLINE_S, QueuedSink


@dataclass(frozen=True)
class _Delivery:
    event_type: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class _Unanswered:
    """A failure another attempt could mend."""

    asked_wait_s: float = 0.0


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
            unanswered = await self._post(delivery, attempt)
            if unanswered is None:
                return True
            if attempt < self._config.max_attempts:
                await asyncio.sleep(
                    max(delay, min(unanswered.asked_wait_s, _MAX_ASKED_WAIT_S))
                )
                delay *= 2
        return False

    async def _post(self, delivery: _Delivery, attempt: int) -> _Unanswered | None:
        """None where it was delivered. A refusal another attempt could not mend
        raises."""
        try:
            response = await self._client.post(
                str(self._config.url), json=delivery.payload
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as error:
            if not transient(error.response.status_code):
                raise
            return _Unanswered(retry_after_s(error.response, utc_now()) or 0.0)
        except httpx2.TransportError:
            return _Unanswered()
        journal.write(entries.WebhookPosted(event=delivery.event_type, attempt=attempt))
        return None

    async def stop(self, *, deadline_s: float = STOP_DEADLINE_S) -> None:
        await super().stop(deadline_s=deadline_s)
        await self._client.aclose()

    async def handle(self, event: PlaybackEvent) -> None:
        self._enqueue(_Delivery(event.type, build_payload(event, self._previous_event)))
        self._previous_event = event


_MAX_ASKED_WAIT_S = 15.0
"""Deliveries go out in order, so a wait holds back every later event. It also ends
within STOP_DEADLINE_S."""


SCHEMA = 1
"""The payload's format version. Raise it only when an existing field changes
meaning."""


def build_payload(
    event: PlaybackEvent, previous_event: PlaybackEvent | None
) -> dict[str, Any]:
    return {
        "v": SCHEMA,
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
            body["corrects"] = event.corrects
        case TrackEnded():
            body["ended_side"] = event.side_ended
            body["ended_record"] = event.record_ended
        case PlaybackEnded():
            body |= _ending_object(event.ending)
        case _:
            pass
    return body


def _now_playing_object(now_playing: NowPlayingSnapshot) -> dict[str, Any]:
    next_track = now_playing.next_track
    return {
        "release": asdict(now_playing.release),
        "track": asdict(now_playing.track),
        "next_track": None if next_track is None else asdict(next_track),
        "play_offset_ms": now_playing.play_offset_ms,
        "acrcloud_id": now_playing.fingerprint_id,
        "title_similarity": now_playing.title_similarity,
        "settled": now_playing.settled,
    }


def _ending_object(ending: Ending) -> dict[str, Any]:
    match ending:
        case Lifted():
            return {"ended_side": False, "ended_record": False}
        case PlayedOut():
            return {
                "ended_side": True,
                "ended_record": isinstance(ending, RecordEnded),
                **_fact_field(ending.fact),
                **_suggestion_field(ending.suggestion),
            }


def _fact_field(fact: Fact | None) -> dict[str, Any]:
    return {} if fact is None else {"fact": asdict(fact)}


def _suggestion_field(suggestion: SuggestedRelease | None) -> dict[str, Any]:
    return {} if suggestion is None else {"suggestion": asdict(suggestion)}
