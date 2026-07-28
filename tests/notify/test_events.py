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

    async def start(self):
        pass

    async def stop(self):
        pass

    async def handle(self, event, previous):
        self.seen.append((event.state, previous.state if previous else None))


class BrokenSink(CapturingSink):
    async def handle(self, event, previous):
        raise RuntimeError("display fell off the shelf")


async def test_dispatcher_chains_each_event_to_its_predecessor():
    sink = CapturingSink()
    dispatcher = EventDispatcher([sink])

    await dispatcher.dispatch(event(State.NEEDLE_DOWN, State.IDLE))
    await dispatcher.dispatch(event(State.PLAYING, State.NEEDLE_DOWN))

    assert sink.seen == [
        (State.NEEDLE_DOWN, None),
        (State.PLAYING, State.NEEDLE_DOWN),
    ]


async def test_failing_sink_does_not_reach_the_others():
    healthy = CapturingSink()
    dispatcher = EventDispatcher([BrokenSink(), healthy])

    await dispatcher.dispatch(event(State.PLAYING, State.NEEDLE_DOWN))

    assert healthy.seen == [(State.PLAYING, None)]


class UnstartableSink(CapturingSink):
    async def start(self):
        raise RuntimeError("no panel on the bus")


async def test_sink_that_cannot_start_does_not_take_the_session_with_it():
    healthy = CapturingSink()
    dispatcher = EventDispatcher([UnstartableSink(), healthy])

    await dispatcher.start()
    await dispatcher.dispatch(event(State.PLAYING, State.NEEDLE_DOWN))

    # A panel that fails to initialize is one output missing. Left to
    # propagate it kills the process before the loop starts, and the service
    # manager restarts into the same failure for as long as the hardware is
    # broken.
    assert healthy.seen == [(State.PLAYING, None)]
