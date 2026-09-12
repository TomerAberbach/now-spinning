from __future__ import annotations

from datetime import timedelta

from now_spinning.example import load
from now_spinning.example.replay import REPLAY_EPOCH, Clock, drive
from now_spinning.notify.sinks import EventSink
from now_spinning.playback import PlaybackEvent
from tests.paths import EXAMPLES


async def test_events_are_stamped_from_the_replay_clock() -> None:
    stamps: list[tuple[float, PlaybackEvent]] = []

    class _Sink(EventSink):
        def __init__(self, clock: Clock):
            self._clock = clock

        async def handle(self, event: PlaybackEvent) -> None:
            stamps.append((self._clock.now, event))

    await drive(load(EXAMPLES / "big-talk" / "data.jsonl"), _Sink)

    # A held event is stamped where it happened and emitted later, so a
    # stamp is at or before the dispatch, and on the replay's clock.
    assert stamps
    assert [
        (t, event.type)
        for t, event in stamps
        if not REPLAY_EPOCH <= event.occurred_at <= REPLAY_EPOCH + timedelta(seconds=t)
    ] == []
