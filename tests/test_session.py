"""The run loop: a source that stopped delivering."""

import pytest

from record_keeper.audio.capture import AudioStalled
from record_keeper.config import Config
from record_keeper.session import Session
from tests import fakes


async def test_stalled_source_aborts_the_run_loop_instead_of_reading_stale_audio() -> (
    None
):
    source = fakes.SilentSource(stalled=True)
    session = Session(Config(), source, fakes.album(source=source).album)

    with pytest.raises(AudioStalled):
        await session.run()

    assert source.stopped
