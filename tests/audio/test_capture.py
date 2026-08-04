"""Ring buffer reads and detection of a capture device that has died."""

import numpy as np
import pytest

from now_spinning.audio import Pcm
from now_spinning.audio.capture import DeviceCapture, RingBuffer
from now_spinning.config import AudioConfig


class FakeClock:
    """Stands in for the monotonic clock the stall detector reads."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def block(frames: int, channels: int = 2) -> Pcm:
    return np.ones((frames, channels), dtype=np.int16)


class FakeStream:
    """Stands in for the PortAudio input stream, the one thing here that needs
    hardware."""

    def __init__(self, **settings: object) -> None:
        self.settings = settings
        self.started = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        pass


def started_capture(clock: FakeClock) -> DeviceCapture:
    """A capture whose stream is up but has delivered nothing yet."""
    device = DeviceCapture(AudioConfig(), clock=clock, open_stream=FakeStream)
    device.start()
    return device


def test_ring_returns_the_most_recent_frames_in_arrival_order() -> None:
    ring = RingBuffer(capacity_frames=4, channels=1)

    ring.write(np.array([[1], [2], [3]], dtype=np.int16))
    ring.write(np.array([[4], [5]], dtype=np.int16))

    assert ring.read_latest(3).ravel().tolist() == [3, 4, 5]


def test_ring_reads_only_what_has_been_written() -> None:
    ring = RingBuffer(capacity_frames=8, channels=1)

    ring.write(np.array([[1], [2]], dtype=np.int16))

    assert ring.read_latest(5).ravel().tolist() == [1, 2]


def test_capture_that_never_opened_a_stream_is_not_stalled(clock: FakeClock) -> None:
    device = DeviceCapture(AudioConfig())

    clock.now += 3600.0

    assert not device.stalled


def test_capture_delivering_blocks_is_not_stalled(clock: FakeClock) -> None:
    device = started_capture(clock)

    clock.now += 4.0
    device.accept_block(block(4410))
    clock.now += 4.0

    assert not device.stalled


def test_capture_whose_blocks_stopped_arriving_is_stalled(clock: FakeClock) -> None:
    device = started_capture(clock)

    device.accept_block(block(4410))
    clock.now += 30.0

    assert device.stalled


def test_stream_that_never_delivered_its_first_block_is_stalled(
    clock: FakeClock,
) -> None:
    device = started_capture(clock)

    clock.now += 30.0

    assert device.stalled


def test_dropped_blocks_are_counted_rather_than_logged(clock: FakeClock) -> None:
    device = started_capture(clock)

    device.accept_block(block(4410), overflowed=True)
    device.accept_block(block(4410))
    device.accept_block(block(4410), overflowed=True)

    assert device.dropped_blocks == 2
