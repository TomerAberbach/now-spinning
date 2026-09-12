"""Event fan-out: previous-event chaining and sink failure isolation."""

import json
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import journal
from now_spinning.notify.sinks import EventDispatcher, EventSink
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    Suggested,
    TrackIdentified,
    TrackInfo,
    TrackStarted,
)


def needle_down() -> PlaybackStarted:
    return PlaybackStarted(occurred_at=datetime.now(UTC))


def track_started() -> TrackStarted:
    return TrackStarted(occurred_at=datetime.now(UTC))


class CapturingSink(EventSink):
    def __init__(self) -> None:
        self.seen: list[str] = []

    async def handle(self, event: PlaybackEvent) -> None:
        self.seen.append(event.type)


class BrokenSink(CapturingSink):
    async def handle(self, event: PlaybackEvent) -> None:
        raise RuntimeError("display fell off the shelf")


async def test_dispatcher_fans_every_event_out_in_order() -> None:
    sink = CapturingSink()
    dispatcher = EventDispatcher([sink])

    await dispatcher.dispatch(needle_down())
    await dispatcher.dispatch(track_started())

    assert sink.seen == ["playback_started", "track_started"]


async def test_failing_sink_does_not_reach_the_others() -> None:
    healthy = CapturingSink()
    dispatcher = EventDispatcher([BrokenSink(), healthy])

    await dispatcher.dispatch(track_started())

    assert healthy.seen == ["track_started"]


class UnstartableSink(CapturingSink):
    def __init__(self) -> None:
        super().__init__()
        self.stopped = False

    async def start(self) -> None:
        raise RuntimeError("no panel on the bus")

    async def stop(self, *, deadline_s: float = 0.0) -> None:
        self.stopped = True


async def test_sink_that_cannot_start_does_not_take_the_session_with_it() -> None:
    healthy = CapturingSink()
    dispatcher = EventDispatcher([UnstartableSink(), healthy])

    async with dispatcher:
        await dispatcher.dispatch(track_started())

    # A panel that fails to initialize is one output missing. Left to
    # propagate it kills the process before the loop starts, and the service
    # manager restarts into the same failure for as long as the hardware is
    # broken.
    assert healthy.seen == ["track_started"]


async def test_sink_that_never_opened_receives_nothing() -> None:
    """It has nothing to deliver through: an event handed to it anyway
    queues behind a worker that never started, for the life of the process."""
    broken = UnstartableSink()

    async with EventDispatcher([broken]) as dispatcher:
        await dispatcher.dispatch(track_started())

    assert broken.seen == []


async def test_sink_that_never_opened_is_not_asked_to_close() -> None:
    broken = UnstartableSink()

    async with EventDispatcher([broken]):
        pass

    # Closing something never opened is how one failure becomes two.
    assert not broken.stopped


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


async def test_the_journal_says_which_identification_replaced_a_conclusion(
    journal_file: Path,
) -> None:
    """A segue the overrun check caught reaches the sinks as a correction and
    as no boundary of its own, so without the flag the journal shows a track
    change as a bare identification."""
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


async def test_the_journal_says_what_a_playback_ending_carried(
    journal_file: Path,
) -> None:
    """A display draws an ending with a suggestion or a fact as the end of
    the side, so the journal has to show what put that screen there."""
    dispatcher = EventDispatcher([])
    at = datetime(2026, 1, 1, tzinfo=UTC)

    await dispatcher.dispatch(PlaybackEnded(occurred_at=at))
    await dispatcher.dispatch(
        PlaybackEnded(
            occurred_at=at,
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
        (e["record_ended"], e.get("play_next_release_id"), e.get("fact_shape"))
        for e in written
        if e["kind"] == "event.playback_ended"
    ] == [(False, None, None), (True, 2, "long_side_ahead")]
