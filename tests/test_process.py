"""The loop: a source that stopped delivering."""

import pytest

from now_spinning.audio.capture import AudioStalledError
from now_spinning.config import Config
from now_spinning.process import Process
from tests import fakes


async def test_stalled_source_aborts_the_loop_instead_of_reading_stale_audio() -> None:
    source = fakes.SilentSource(stalled=True)
    album = fakes.album(source=source).album
    process = Process(source, album, block_ms=Config().audio.block_ms)

    with pytest.raises(AudioStalledError):
        await process.run()

    assert source.stopped
