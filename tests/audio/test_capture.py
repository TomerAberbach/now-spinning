"""Ring buffer reads and detection of a capture device that has died."""

import numpy as np
import pytest

from record_keeper.audio import capture
from record_keeper.audio.capture import DeviceCapture, RingBuffer
from record_keeper.config import AudioConfig


class FakeClock:
    """Stands in for the monotonic clock the stall detector reads."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(capture.time, "monotonic", fake)
    return fake


def block(frames: int, channels: int = 2) -> np.ndarray:
    return np.ones((frames, channels), dtype=np.int16)


def started_capture(clock) -> DeviceCapture:
    """A capture whose PortAudio stream is up but has delivered nothing yet."""
    device = DeviceCapture(AudioConfig())
    device._last_block_at = clock.now
    return device


def test_ring_returns_the_most_recent_frames_in_arrival_order():
    ring = RingBuffer(capacity_frames=4, channels=1)

    ring.write(np.array([[1], [2], [3]], dtype=np.int16))
    ring.write(np.array([[4], [5]], dtype=np.int16))

    assert ring.read_latest(3).ravel().tolist() == [3, 4, 5]


def test_ring_reads_only_what_has_been_written():
    ring = RingBuffer(capacity_frames=8, channels=1)

    ring.write(np.array([[1], [2]], dtype=np.int16))

    assert ring.read_latest(5).ravel().tolist() == [1, 2]


def test_capture_that_never_opened_a_stream_is_not_stalled(clock):
    device = DeviceCapture(AudioConfig())

    clock.now += 3600.0

    assert not device.stalled


def test_capture_delivering_blocks_is_not_stalled(clock):
    device = started_capture(clock)

    clock.now += 4.0
    device._callback(block(4410), 4410, None, None)
    clock.now += 4.0

    assert not device.stalled


def test_capture_whose_blocks_stopped_arriving_is_stalled(clock):
    device = started_capture(clock)

    device._callback(block(4410), 4410, None, None)
    clock.now += 30.0

    assert device.stalled


def test_stream_that_never_delivered_its_first_block_is_stalled(clock):
    device = started_capture(clock)

    clock.now += 30.0

    assert device.stalled


def test_overruns_are_counted_rather_than_logged(clock):
    device = started_capture(clock)

    device._callback(block(4410), 4410, None, "input overflow")
    device._callback(block(4410), 4410, None, None)
    device._callback(block(4410), 4410, None, "input overflow")

    assert device.overruns == 2
