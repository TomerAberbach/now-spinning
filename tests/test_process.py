import pytest

from now_spinning.audio.source import AudioStalledError
from now_spinning.config import Config
from now_spinning.process import Process
from tests import fakes


async def test_stalled_source_aborts_the_loop_instead_of_reading_stale_audio() -> None:
    source = fakes.SilentSource(stalled=True)
    album_session = fakes.album_session(audio_source=source).album_session
    process = Process(source, album_session, block_ms=Config().audio.block_ms)

    with pytest.raises(AudioStalledError):
        await process.run()

    assert source.stopped
