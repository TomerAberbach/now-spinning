"""Event fan-out: previous-event chaining and sink failure isolation."""

from datetime import UTC, datetime

from record_keeper.models import State
from record_keeper.notify.events import Event, EventDispatcher


def event(state, previous_state):
    return Event(
        state=state, previous_state=previous_state, occurred_at=datetime.now(UTC)
    )


class CapturingSink:
    def __init__(self):
        self.seen = []

    def start(self):
        pass

    def stop(self):
        pass

    def handle(self, event, previous):
        self.seen.append((event.state, previous.state if previous else None))


class BrokenSink(CapturingSink):
    def handle(self, event, previous):
        raise RuntimeError("display fell off the shelf")


def test_dispatcher_chains_each_event_to_its_predecessor():
    sink = CapturingSink()
    dispatcher = EventDispatcher([sink])

    dispatcher.dispatch(event(State.NEEDLE_DOWN, State.IDLE))
    dispatcher.dispatch(event(State.PLAYING, State.NEEDLE_DOWN))

    assert sink.seen == [
        (State.NEEDLE_DOWN, None),
        (State.PLAYING, State.NEEDLE_DOWN),
    ]


def test_failing_sink_does_not_reach_the_others():
    healthy = CapturingSink()
    dispatcher = EventDispatcher([BrokenSink(), healthy])

    dispatcher.dispatch(event(State.PLAYING, State.NEEDLE_DOWN))

    assert healthy.seen == [(State.PLAYING, None)]
