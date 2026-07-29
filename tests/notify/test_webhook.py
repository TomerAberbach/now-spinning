"""Webhook payload contract: event objects with previous-event chaining."""

from datetime import UTC, datetime

from record_keeper.config import WebhookConfig
from record_keeper.models import State
from record_keeper.notify.events import Event
from record_keeper.notify.webhook import WebhookSink, build_payload

TRACK_CONTEXT = {"artist": "Chet Baker", "track_title": "Let's Get Lost"}
# A sink is only ever built for an enabled webhook, which always has a url.
ENABLED = WebhookConfig(enabled=True, url="https://example.com/now-playing")


def playing_event():
    return Event(
        state=State.PLAYING,
        previous_state=State.NEEDLE_DOWN,
        occurred_at=datetime.now(UTC),
        now_playing=TRACK_CONTEXT,
    )


def stopped_event():
    return Event(
        state=State.STOPPED,
        previous_state=State.PLAYING,
        occurred_at=datetime.now(UTC),
    )


def test_playing_payload_spreads_context_into_event():
    payload = build_payload(playing_event(), None)

    assert payload["event"]["type"] == "playing"
    assert payload["event"]["artist"] == "Chet Baker"
    assert payload["previous_event"] is None
    assert payload["occurred_at"].endswith("Z")


def test_non_playing_payload_has_bare_event_and_chained_previous():
    payload = build_payload(stopped_event(), playing_event())

    assert payload["event"] == {"type": "stopped"}
    assert payload["previous_event"] == {"type": "playing", **TRACK_CONTEXT}


async def test_sink_queues_payloads_in_order():
    sink = WebhookSink(ENABLED)
    playing = playing_event()

    await sink.handle(playing, None)
    await sink.handle(stopped_event(), playing)

    first = sink._queue.get_nowait()
    second = sink._queue.get_nowait()
    assert first["previous_event"] is None
    assert second["previous_event"] == {"type": "playing", **TRACK_CONTEXT}
    assert second["event"] == {"type": "stopped"}


async def test_stop_leaves_a_borrowed_client_open():
    class FakeClient:
        closed = False

        async def aclose(self):
            self.closed = True

    client = FakeClient()
    sink = WebhookSink(ENABLED, session=client)

    await sink.stop()

    assert not client.closed  # the caller's to share and to close
