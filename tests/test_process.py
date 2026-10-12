import asyncio
import logging
import time
from typing import Self

import pytest

from now_spinning.audio.source import AudioStalledError
from now_spinning.config import Config
from now_spinning.process import Process, StopRequest
from tests import fakes


async def test_stalled_source_aborts_the_loop_instead_of_reading_stale_audio() -> None:
    source = fakes.SilentSource(stalled=True)
    process = a_process(source)

    with pytest.raises(AudioStalledError):
        await process.run()

    assert source.stopped


async def test_a_stop_asked_for_before_the_loop_began_keeps_it_from_starting() -> None:
    source = fakes.SilentSource(stalled=True)
    process = a_process(source)

    process.stop()
    await process.run()

    assert source.stopped


async def test_a_slow_start_is_not_the_loop_falling_behind(
    caplog: pytest.LogCaptureFixture,
) -> None:
    block_s = Config().audio.block_ms / 1000.0
    process = a_process(SlowToStartSource(start_s=3 * block_s))

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        await process.run()

    assert caplog.messages == []


async def test_a_slow_first_step_is_not_the_loop_falling_behind(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The first step is where the audio source opens and the first block
    arrives, which takes seconds on a Pi."""
    block_s = Config().audio.block_ms / 1000.0
    process = a_process(SlowToStartSource(start_s=0.0))
    steps = 0

    def slow_first_step() -> None:
        nonlocal steps
        steps += 1
        if steps == 1:
            time.sleep(3 * block_s)

    with caplog.at_level(logging.WARNING, logger="now_spinning"):
        await process.run(heartbeat=slow_first_step)

    assert caplog.messages == []


class SlowToStartSource(fakes.FakeSource):
    """Starts as slowly as a panel opening, and runs out after one block."""

    def __init__(self, *, start_s: float):
        self._start_s = start_s
        self._reads = 0

    async def __aenter__(self) -> Self:
        time.sleep(self._start_s)
        return self

    @property
    def finished(self) -> bool:
        self._reads += 1
        return self._reads > 1


async def test_a_stop_request_cancels_the_startup_work_it_arrives_during() -> None:
    stop_request = StopRequest()
    cancelled = asyncio.Event()

    async def startup_work() -> int:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return 1

    asyncio.get_running_loop().call_later(0.01, stop_request.request)
    answer = await stop_request.unless_requested(startup_work())

    assert answer is None
    assert cancelled.is_set()


async def test_startup_work_that_finishes_first_answers() -> None:
    stop_request = StopRequest()

    async def startup_work() -> int:
        return 1

    assert await stop_request.unless_requested(startup_work()) == 1
    assert not stop_request.requested


async def test_a_stop_requested_before_the_process_exists_reaches_it() -> None:
    stop_request = StopRequest()
    source = fakes.SilentSource(stalled=True)
    process = a_process(source)

    stop_request.request()
    stop_request.attach(process)
    await process.run()

    assert source.stopped


def a_process(source: fakes.FakeSource) -> Process:
    album_session = fakes.album_session(audio_source=source).album_session
    return Process(source, album_session, block_ms=Config().audio.block_ms)
