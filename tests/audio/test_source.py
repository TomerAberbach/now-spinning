import numpy as np
import pytest

from now_spinning.audio.device import DeviceAudioSource
from now_spinning.audio.pcm import Pcm
from now_spinning.audio.source import RingBuffer
from now_spinning.config import AudioConfig
from tests import fakes


@pytest.fixture
def clock() -> fakes.Clock:
    return fakes.Clock(1000.0)


def test_ring_returns_the_most_recent_frames_in_arrival_order() -> None:
    ring_buffer = RingBuffer(capacity_frames=4, channels=1)

    ring_buffer.write(np.array([[1], [2], [3]], dtype=np.int16))
    ring_buffer.write(np.array([[4], [5]], dtype=np.int16))

    assert ring_buffer.read_latest(3).ravel().tolist() == [3, 4, 5]


def test_ring_reads_only_what_has_been_written() -> None:
    ring_buffer = RingBuffer(capacity_frames=8, channels=1)

    ring_buffer.write(np.array([[1], [2]], dtype=np.int16))

    assert ring_buffer.read_latest(5).ravel().tolist() == [1, 2]


def test_a_device_source_that_never_opened_a_stream_is_not_stalled(
    clock: fakes.Clock,
) -> None:
    source = DeviceAudioSource(AudioConfig())

    clock.now += 3600.0

    assert not source.stalled


async def test_a_device_source_delivering_blocks_is_not_stalled(
    clock: fakes.Clock,
) -> None:
    source = await started_source(clock)

    clock.now += 4.0
    source.accept_block(block(4410))
    clock.now += 4.0

    assert not source.stalled


async def test_a_device_source_whose_blocks_stopped_arriving_is_stalled(
    clock: fakes.Clock,
) -> None:
    source = await started_source(clock)

    source.accept_block(block(4410))
    clock.now += 30.0

    assert source.stalled


async def test_stream_that_never_delivered_its_first_block_is_stalled(
    clock: fakes.Clock,
) -> None:
    source = await started_source(clock)

    clock.now += 30.0

    assert source.stalled


async def test_a_closed_device_source_is_not_stalled(clock: fakes.Clock) -> None:
    source = await started_source(clock)

    await source.__aexit__(None, None, None)
    clock.now += 30.0

    assert not source.stalled


async def test_dropped_blocks_are_counted_rather_than_logged(
    clock: fakes.Clock,
) -> None:
    source = await started_source(clock)

    source.accept_block(block(4410), overflowed=True)
    source.accept_block(block(4410))
    source.accept_block(block(4410), overflowed=True)

    assert source.dropped_blocks == 2


async def started_source(clock: fakes.Clock) -> DeviceAudioSource:
    source = DeviceAudioSource(AudioConfig(), clock=clock, open_stream=FakeStream)
    return await source.__aenter__()


class FakeStream:
    def __init__(self, **settings: object) -> None:
        self.settings = settings
        self.started = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def close(self) -> None:
        pass


def block(frames: int, channels: int = 2) -> Pcm:
    return np.ones((frames, channels), dtype=np.int16)
