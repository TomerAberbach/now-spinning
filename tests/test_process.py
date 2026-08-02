"""The loop: a source that stopped delivering."""

import pytest

from record_keeper.audio.capture import AudioStalledError
from record_keeper.config import Config
from record_keeper.process import Process
from tests import fakes


async def test_stalled_source_aborts_the_loop_instead_of_reading_stale_audio() -> None:
    source = fakes.SilentSource(stalled=True)
    process = Process(Config(), source, fakes.album(source=source).album)

    with pytest.raises(AudioStalledError):
        await process.run()

    assert source.stopped
