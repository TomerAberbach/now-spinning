"""Webhook payload contract: event objects with previous-event chaining."""

from datetime import UTC, datetime
from typing import Any, cast

import httpx2
from pydantic import HttpUrl

from record_keeper.config import WebhookConfig
from record_keeper.notify.webhook import WebhookSink, build_payload
from record_keeper.playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    TrackIdentified,
    UpNext,
)

TRACK_CONTEXT = NowPlayingSnapshot(
    artist="Chet Baker",
    release_title="Chet Baker Sings",
    discogs_release_id=1,
    side="A",
    track_position="A4",
    track_index=4,
    track_title="Let's Get Lost",
    play_offset_ms=15_000,
    duration_ms=210_000,
    fingerprint_id="acr-1",
    match_similarity=92.0,
    cover_image=None,
    next_track=UpNext(
        side="A",
        track_position="A5",
        track_index=5,
        track_title="Daybreak",
        duration_ms=None,
    ),
)
# The documented wire format, in full: every snapshot field lands in the
# event object, nulls included, with next_track nested.
TRACK_CONTEXT_WIRE: dict[str, Any] = {
    "artist": "Chet Baker",
    "release_title": "Chet Baker Sings",
    "discogs_release_id": 1,
    "side": "A",
    "track_position": "A4",
    "track_index": 4,
    "track_title": "Let's Get Lost",
    "play_offset_ms": 15_000,
    "duration_ms": 210_000,
    "fingerprint_id": "acr-1",
    "match_similarity": 92.0,
    "cover_image": None,
    "next_track": {
        "side": "A",
        "track_position": "A5",
        "track_index": 5,
        "track_title": "Daybreak",
        "duration_ms": None,
    },
}
# A sink is only ever built for an enabled webhook, which always has a url.
ENABLED = WebhookConfig(enabled=True, url=HttpUrl("https://example.com/now-playing"))


def playing_event() -> TrackIdentified:
    return TrackIdentified(occurred_at=datetime.now(UTC), now_playing=TRACK_CONTEXT)


def stopped_event() -> PlaybackEnded:
    return PlaybackEnded(occurred_at=datetime.now(UTC))


def test_playing_payload_spreads_context_into_event() -> None:
    payload = build_payload(playing_event(), None)

    assert payload["event"] == {"type": "track_identified", **TRACK_CONTEXT_WIRE}
    assert payload["previous_event"] is None
    assert payload["occurred_at"].endswith("Z")


def test_non_playing_payload_has_bare_event_and_chained_previous() -> None:
    payload = build_payload(stopped_event(), playing_event())

    assert payload["event"] == {"type": "playback_ended"}
    assert payload["previous_event"] == {
        "type": "track_identified",
        **TRACK_CONTEXT_WIRE,
    }


async def test_sink_queues_payloads_in_order() -> None:
    sink = WebhookSink(ENABLED)
    playing = playing_event()

    await sink.handle(playing)
    await sink.handle(stopped_event())

    first = sink._queue.get_nowait().payload
    second = sink._queue.get_nowait().payload
    assert first["previous_event"] is None
    assert second["previous_event"] == {
        "type": "track_identified",
        **TRACK_CONTEXT_WIRE,
    }
    assert second["event"] == {"type": "playback_ended"}


async def test_stop_leaves_a_borrowed_client_open() -> None:
    class FakeClient:
        closed = False

        async def aclose(self) -> None:
            self.closed = True

    client = FakeClient()
    sink = WebhookSink(ENABLED, client=cast("httpx2.AsyncClient", client))

    await sink.stop()

    assert not client.closed  # the caller's to share and to close
