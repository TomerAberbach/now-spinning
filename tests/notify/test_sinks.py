import asyncio
import json
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from now_spinning import journal
from now_spinning.journal.reader import of_kind
from now_spinning.notify.sinks import Enricher, EventDispatcher, EventSink
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SuggestedRelease,
    TrackIdentified,
    TrackInfo,
    TrackStarted,
)
from tests import fakes


async def test_dispatcher_fans_every_event_out_in_order() -> None:
    sink = CapturingSink()
    dispatcher = EventDispatcher([sink])

    await dispatcher.dispatch(needle_down())
    await dispatcher.dispatch(track_started())

    assert sink.seen == ["playback_started", "track_started"]


async def test_failing_sink_does_not_reach_the_others() -> None:
    healthy_sink = CapturingSink()
    dispatcher = EventDispatcher([BrokenSink(), healthy_sink])

    await dispatcher.dispatch(track_started())

    assert healthy_sink.seen == ["track_started"]


async def test_sink_that_cannot_start_does_not_take_the_session_with_it() -> None:
    healthy_sink = CapturingSink()
    dispatcher = EventDispatcher([UnstartableSink(), healthy_sink])

    async with dispatcher:
        await dispatcher.dispatch(track_started())

    assert healthy_sink.seen == ["track_started"]


async def test_sink_that_never_opened_receives_nothing() -> None:
    broken_sink = UnstartableSink()

    async with EventDispatcher([broken_sink]) as dispatcher:
        await dispatcher.dispatch(track_started())

    assert broken_sink.seen == []


def track_started() -> TrackStarted:
    return TrackStarted(occurred_at=datetime.now(UTC))


async def test_sink_that_never_opened_is_not_asked_to_close() -> None:
    broken_sink = UnstartableSink()

    async with EventDispatcher([broken_sink]):
        pass

    assert not broken_sink.stopped


async def test_the_journal_says_which_identification_replaced_a_conclusion(
    journal_file: Path,
) -> None:
    dispatcher = EventDispatcher([])

    await dispatcher.dispatch(_identified(corrects=False))
    await dispatcher.dispatch(_identified(corrects=True))

    journal.close()
    written = [json.loads(line) for line in journal_file.read_text().splitlines()]
    assert [
        entry.get("corrects")
        for entry in written
        if entry["kind"] == "event.track_identified"
    ] == [False, True]


def _identified(*, corrects: bool) -> TrackIdentified:
    return TrackIdentified(
        occurred_at=datetime.now(UTC),
        now_playing=NowPlayingSnapshot(
            release=ReleaseInfo(
                discogs_id=1,
                artist="Bill Evans",
                title="Sunday at the Village Vanguard",
                cover_image=None,
            ),
            track=TrackInfo(
                side="A",
                position="A2",
                index=2,
                title="Gloria's Step",
                duration_ms=360_000,
            ),
            play_offset_ms=0,
            fingerprint_id="x",
            match_similarity=1.0,
            next_track=None,
        ),
        corrects=corrects,
    )


async def test_the_journal_says_what_a_playback_ending_carried(
    journal_file: Path,
) -> None:
    dispatcher = EventDispatcher([])
    at = datetime(2026, 1, 1, tzinfo=UTC)

    await dispatcher.dispatch(fakes.ended_playback(at))
    await dispatcher.dispatch(
        fakes.ended_playback(
            at,
            RecordEnded(
                release_id=1,
                side="B",
                suggestion=SuggestedRelease(
                    release=ReleaseInfo(
                        discogs_id=2,
                        artist="Chet Baker",
                        title="Chet Baker Sings",
                        cover_image=None,
                    ),
                    shared=(),
                ),
                fact=Fact(
                    text="Side B runs 17:29", shape="long_side_ahead", group="ahead"
                ),
            ),
        )
    )

    journal.close()
    written = [json.loads(line) for line in journal_file.read_text().splitlines()]
    assert [
        (
            entry["record_ended"],
            entry.get("suggestion_release_id"),
            entry.get("fact_shape"),
        )
        for entry in written
        if entry["kind"] == "event.playback_ended"
    ] == [(False, None, None), (True, 2, "long_side_ahead")]


async def test_an_event_dispatched_while_an_ending_is_filled_in_waits_behind_it() -> (
    None
):
    sink = CapturingSink()
    enricher = HeldEnricher()
    dispatcher = EventDispatcher([sink], enricher=enricher)
    await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))
    await asyncio.sleep(0)

    await dispatcher.dispatch(needle_down())

    assert sink.seen == []
    enricher.let.set()
    await dispatcher.drain()
    assert sink.seen == ["playback_ended", "playback_started"]


async def test_an_ending_whose_fill_in_raises_goes_out_as_it_was() -> None:
    sink = CapturingSink()
    dispatcher = EventDispatcher([sink], enricher=BrokenEnricher())

    await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))
    await dispatcher.dispatch(needle_down())
    await dispatcher.drain()

    assert sink.seen == ["playback_ended", "playback_started"]


class CapturingSink(EventSink):
    def __init__(self) -> None:
        self.seen: list[str] = []

    async def handle(self, event: PlaybackEvent) -> None:
        self.seen.append(event.type)


def needle_down() -> PlaybackStarted:
    return PlaybackStarted(occurred_at=datetime.now(UTC))


class BrokenSink(CapturingSink):
    async def handle(self, event: PlaybackEvent) -> None:
        raise RuntimeError("display fell off the shelf")


class UnstartableSink(CapturingSink):
    def __init__(self) -> None:
        super().__init__()
        self.stopped = False

    async def start(self) -> None:
        raise RuntimeError("no panel on the bus")

    async def stop(self, *, deadline_s: float = 0.0) -> None:
        self.stopped = True


class BrokenEnricher(Enricher):
    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded]:
        return self._raise()

    async def _raise(self) -> PlaybackEnded:
        raise RuntimeError("the archive is unreadable")


async def test_closing_gives_up_on_a_late_fill_in_and_still_stops_the_sinks() -> None:
    sink = StoppableSink()
    dispatcher = EventDispatcher([sink], enricher=HeldEnricher(), stop_deadline_s=0.05)

    async with dispatcher:
        await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))

    assert sink.stopped


class HeldEnricher(Enricher):
    """Fills an ending in once ``let`` is set."""

    def __init__(self) -> None:
        self.let = asyncio.Event()

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded]:
        return self._wait(event)

    async def _wait(self, event: PlaybackEnded) -> PlaybackEnded:
        await self.let.wait()
        return event


class StoppableSink(CapturingSink):
    def __init__(self) -> None:
        super().__init__()
        self.stopped = False

    async def stop(self, *, deadline_s: float = 0.0) -> None:
        self.stopped = True


async def test_an_ending_not_filled_in_by_the_deadline_goes_out_as_it_was(
    journal_file: Path,
) -> None:
    sink = CapturingSink()
    dispatcher = EventDispatcher(
        [sink], enricher=HeldEnricher(), enrich_deadline_s=0.01
    )

    await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))
    await dispatcher.dispatch(needle_down())
    await dispatcher.drain()

    assert sink.seen == ["playback_ended", "playback_started"]
    assert [entry["work"] for entry in of_kind(journal_file, "work.timed_out")] == [
        "ending"
    ]


async def test_two_endings_are_filled_in_one_after_the_other() -> None:
    enricher = OverlapNotingEnricher()
    dispatcher = EventDispatcher([CapturingSink()], enricher=enricher)

    await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))
    await dispatcher.dispatch(fakes.ended_playback(datetime.now(UTC)))
    await dispatcher.drain()

    assert enricher.most_at_once == 1


class OverlapNotingEnricher(Enricher):
    def __init__(self) -> None:
        self.running = 0
        self.most_at_once = 0

    def enrich(self, event: PlaybackEnded) -> Coroutine[Any, Any, PlaybackEnded]:
        return self._note(event)

    async def _note(self, event: PlaybackEnded) -> PlaybackEnded:
        self.running += 1
        self.most_at_once = max(self.most_at_once, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        return event
