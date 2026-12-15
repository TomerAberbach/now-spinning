import asyncio
import json
import time
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
from pydantic import HttpUrl

from now_spinning import journal
from now_spinning.config import WebhookConfig
from now_spinning.journal.reader import of_kind
from now_spinning.notify.webhook import WebhookSink, build_payload
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    SuggestedRelease,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
)
from tests import fakes


def test_an_identified_payload_spreads_the_snapshot_into_the_event() -> None:
    payload = build_payload(identified_event(), None)

    assert payload["v"] == 1
    assert payload["event"] == {"type": "track_identified", **SNAPSHOT_WIRE}
    assert payload["previous_event"] is None
    assert payload["occurred_at"].endswith("Z")


def test_a_track_two_pressings_could_be_says_so() -> None:
    payload = build_payload(
        TrackIdentified(
            occurred_at=datetime.now(UTC),
            now_playing=replace(NOW_PLAYING, settled=False),
        ),
        None,
    )

    assert payload["event"]["settled"] is False
    assert payload["event"]["release"]["discogs_id"] == 1


def test_a_payload_chains_the_event_before_it() -> None:
    payload = build_payload(ended_event(), identified_event())

    assert payload["event"] == LIFTED_WIRE
    assert payload["previous_event"] == {
        "type": "track_identified",
        **SNAPSHOT_WIRE,
    }


async def test_sink_posts_payloads_in_order() -> None:
    posted: list[dict[str, Any]] = []

    def _accept(request: httpx2.Request) -> httpx2.Response:
        posted.append(json.loads(request.content))
        return httpx2.Response(200)

    sink = WebhookSink(ENABLED, transport=httpx2.MockTransport(_accept))

    await sink.start()
    await sink.handle(identified_event())
    await sink.handle(ended_event())
    await sink.stop()

    first, second = posted
    assert first["previous_event"] is None
    assert second["previous_event"] == {
        "type": "track_identified",
        **SNAPSHOT_WIRE,
    }
    assert second["event"] == LIFTED_WIRE


LIFTED_WIRE: dict[str, Any] = {
    "type": "playback_ended",
    "ended_side": False,
    "ended_record": False,
}


SNAPSHOT_WIRE: dict[str, Any] = {
    "release": {
        "discogs_id": 1,
        "artist": "Chet Baker",
        "title": "Chet Baker Sings",
        "cover_image": None,
    },
    "track": {
        "side": "A",
        "position": "A4",
        "index": 4,
        "title": "Let's Get Lost",
        "duration_ms": 210_000,
    },
    "next_track": {
        "side": "A",
        "position": "A5",
        "index": 5,
        "title": "Daybreak",
        "duration_ms": None,
    },
    "play_offset_ms": 15_000,
    "acrcloud_id": "acr-1",
    "title_similarity": 92.0,
    "settled": True,
    "corrects": False,
}


def test_a_record_ending_carries_what_to_play_next() -> None:
    payload = build_payload(
        fakes.ended_playback(
            datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            RecordEnded(
                release=fakes.ENDED_RELEASE,
                side="B",
                suggestion=SuggestedRelease(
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
        "ended_side": True,
        "ended_record": True,
        "suggestion": {
            "release": {
                "discogs_id": 2,
                "artist": "Chet Baker",
                "title": "Chet Baker Sings",
                "cover_image": None,
            },
            "shared": ("Cool Jazz", "Jazz"),
        },
    }


def test_the_last_track_of_a_record_ends_the_side_and_the_record() -> None:
    event = TrackEnded(
        datetime(2026, 8, 8, 21, 30, tzinfo=UTC), side_ended=True, record_ended=True
    )

    payload = build_payload(event, None)

    assert payload["event"] == {
        "type": "track_ended",
        "ended_side": True,
        "ended_record": True,
    }


def test_a_side_ending_with_nothing_to_say_differs_from_a_lifted_needle() -> None:
    payload = build_payload(
        fakes.ended_playback(
            datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            SideEnded(release=fakes.ENDED_RELEASE, side="A"),
        ),
        None,
    )

    assert payload["event"] == {
        "type": "playback_ended",
        "ended_side": True,
        "ended_record": False,
    }


def test_a_correction_is_marked() -> None:
    payload = build_payload(
        replace(identified_event(), corrects=True),
        None,
    )

    assert payload["event"]["corrects"] is True


def test_a_side_ending_carries_its_fact_in_the_payload() -> None:
    fact = Fact(
        text="Side B holds the longest track on the album, at 17:29",
        shape="long_track_ahead",
        group="ahead",
    )

    payload = build_payload(
        fakes.ended_playback(
            datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            SideEnded(release=fakes.ENDED_RELEASE, side="A", fact=fact),
        ),
        None,
    )

    assert payload["event"]["fact"] == {
        "text": "Side B holds the longest track on the album, at 17:29",
        "shape": "long_track_ahead",
        "group": "ahead",
    }


def test_a_side_ending_carries_its_suggestion_in_the_payload() -> None:
    suggestion = SuggestedRelease(
        release=ReleaseInfo(
            discogs_id=2,
            artist="Chet Baker",
            title="Chet Baker Sings",
            cover_image=None,
        ),
        shared=("Cool Jazz",),
    )

    payload = build_payload(
        fakes.ended_playback(
            datetime(2026, 8, 8, 21, 30, tzinfo=UTC),
            SideEnded(release=fakes.ENDED_RELEASE, side="A", suggestion=suggestion),
        ),
        None,
    )

    assert payload["event"]["suggestion"]["release"]["title"] == "Chet Baker Sings"
    assert payload["event"]["ended_record"] is False


def test_an_ending_with_no_fact_carries_no_fact_field() -> None:
    payload = build_payload(
        fakes.ended_playback(datetime(2026, 8, 8, 21, 30, tzinfo=UTC)),
        None,
    )

    assert "fact" not in payload["event"]


async def test_a_delivery_that_raises_costs_one_event_and_not_the_ones_after(
    journal_file: Path,
) -> None:
    posted: list[str] = []

    def _accept(request: httpx2.Request) -> httpx2.Response:
        event_type = json.loads(request.content)["event"]["type"]
        if event_type == "track_identified":
            raise RuntimeError("the transport fell over")
        posted.append(event_type)
        return httpx2.Response(200)

    sink = WebhookSink(ENABLED, transport=httpx2.MockTransport(_accept))

    await sink.start()
    await sink.handle(identified_event())
    await sink.handle(ended_event())
    await sink.stop()

    assert posted == ["playback_ended"]
    journal.close()
    assert of_kind(journal_file, "webhook.failed")


async def test_a_payload_the_receiver_refuses_is_posted_once(
    journal_file: Path,
) -> None:
    posted: list[str] = []

    def _refuse(request: httpx2.Request) -> httpx2.Response:
        posted.append(json.loads(request.content)["event"]["type"])
        return httpx2.Response(422)

    sink = WebhookSink(ENABLED, transport=httpx2.MockTransport(_refuse))

    await sink.start()
    await sink.handle(identified_event())
    await sink.stop()

    assert posted == ["track_identified"]
    assert of_kind(journal_file, "webhook.failed")


async def test_a_server_error_is_posted_again() -> None:
    statuses = iter([503, 200])
    posted: list[str] = []

    def _recover(request: httpx2.Request) -> httpx2.Response:
        posted.append(json.loads(request.content)["event"]["type"])
        return httpx2.Response(next(statuses))

    sink = WebhookSink(
        ENABLED.model_copy(update={"backoff_base_s": 0.001}),
        transport=httpx2.MockTransport(_recover),
    )

    await sink.start()
    await sink.handle(identified_event())
    await sink.stop()

    assert posted == ["track_identified", "track_identified"]


async def test_a_delivery_waits_as_long_as_the_receiver_asks() -> None:
    answers = iter(
        [httpx2.Response(429, headers={"Retry-After": "0.2"}), httpx2.Response(200)]
    )
    posted_at: list[float] = []

    def _limit_once(request: httpx2.Request) -> httpx2.Response:
        posted_at.append(time.monotonic())
        return next(answers)

    sink = WebhookSink(
        ENABLED.model_copy(update={"backoff_base_s": 0.001}),
        transport=httpx2.MockTransport(_limit_once),
    )

    await sink.start()
    await sink.handle(identified_event())
    await sink.stop()

    [first, second] = posted_at
    assert second - first >= 0.2


async def test_deliveries_left_at_the_deadline_are_journaled(
    journal_file: Path,
) -> None:
    async def _hang(request: httpx2.Request) -> httpx2.Response:
        await asyncio.Event().wait()
        return httpx2.Response(200)

    sink = WebhookSink(ENABLED, transport=httpx2.MockTransport(_hang))

    await sink.start()
    await sink.handle(identified_event())
    await sink.stop(deadline_s=0.01)

    assert [entry["task"] for entry in of_kind(journal_file, "offload.timed_out")] == [
        "webhook"
    ]


def identified_event() -> TrackIdentified:
    return TrackIdentified(occurred_at=datetime.now(UTC), now_playing=NOW_PLAYING)


NOW_PLAYING = NowPlayingSnapshot(
    release=ReleaseInfo(
        discogs_id=1, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
    ),
    track=TrackInfo(
        side="A", position="A4", index=4, title="Let's Get Lost", duration_ms=210_000
    ),
    play_offset_ms=15_000,
    fingerprint_id="acr-1",
    title_similarity=92.0,
    next_track=TrackInfo(
        side="A", position="A5", index=5, title="Daybreak", duration_ms=None
    ),
)


def ended_event() -> PlaybackEnded:
    return fakes.ended_playback(datetime.now(UTC))


ENABLED = WebhookConfig(enabled=True, url=HttpUrl("https://example.com/now-playing"))
