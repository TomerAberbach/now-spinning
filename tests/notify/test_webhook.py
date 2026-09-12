"""Webhook payload contract: event objects with previous-event chaining."""

import json
from datetime import UTC, datetime
from typing import Any, cast

import httpx2
from pydantic import HttpUrl

from now_spinning.config import WebhookConfig
from now_spinning.notify.webhook import WebhookSink, build_payload
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    Suggested,
    TrackIdentified,
    TrackInfo,
)

TRACK_CONTEXT = NowPlayingSnapshot(
    release=ReleaseInfo(
        discogs_id=1, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
    ),
    track=TrackInfo(
        side="A", position="A4", index=4, title="Let's Get Lost", duration_ms=210_000
    ),
    play_offset_ms=15_000,
    fingerprint_id="acr-1",
    match_similarity=92.0,
    next_track=TrackInfo(
        side="A", position="A5", index=5, title="Daybreak", duration_ms=None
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


async def test_sink_posts_payloads_in_order() -> None:
    posted: list[dict[str, Any]] = []

    def _accept(request: httpx2.Request) -> httpx2.Response:
        posted.append(json.loads(request.content))
        return httpx2.Response(200)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(_accept))
    sink = WebhookSink(ENABLED, client=client)

    await sink.start()
    await sink.handle(playing_event())
    await sink.handle(stopped_event())
    await sink.stop()

    first, second = posted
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


def test_a_record_ending_carries_what_to_play_next() -> None:
    """A receiver keeping a shelf of its own gets the suggestion without
    ranking anything itself."""
    payload = build_payload(
        PlaybackEnded(
            occurred_at=datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            ending=RecordEnded(
                release_id=1,
                side="B",
                play_next=Suggested(
                    release=ReleaseInfo(
                        discogs_id=2,
                        artist="Chet Baker",
                        title="Chet Baker Sings",
                        cover_image=None,
                    ),
                    shared=("Cool Jazz", "Jazz"),
                ),
            ),
        ),
        None,
    )

    assert payload["event"] == {
        "type": "playback_ended",
        "record_ended": True,
        "play_next": {
            "artist": "Chet Baker",
            "title": "Chet Baker Sings",
            "discogs_release_id": 2,
            "cover_image": None,
            "shared": ("Cool Jazz", "Jazz"),
        },
    }


def test_a_side_ending_carries_neither() -> None:
    """The needle lifting after side A is a flip, and nothing is decided."""
    payload = build_payload(
        PlaybackEnded(occurred_at=datetime(2026, 8, 8, 21, 30, tzinfo=UTC)), None
    )

    assert payload["event"] == {"type": "playback_ended"}


def test_a_side_ending_carries_its_fact_in_the_payload() -> None:
    fact = Fact(
        text="Side B holds the longest track on the record, at 17:29",
        shape="long_track_ahead",
        group="ahead",
    )

    payload = build_payload(
        PlaybackEnded(
            occurred_at=datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            ending=SideEnded(release_id=1, side="A", fact=fact),
        ),
        None,
    )

    assert payload["event"]["fact"] == {
        "text": "Side B holds the longest track on the record, at 17:29",
        "shape": "long_track_ahead",
        "group": "ahead",
    }


def test_an_ending_with_no_fact_carries_no_fact_field() -> None:
    payload = build_payload(
        PlaybackEnded(occurred_at=datetime(2026, 8, 8, 21, 30, tzinfo=UTC)), None
    )

    assert "fact" not in payload["event"]
