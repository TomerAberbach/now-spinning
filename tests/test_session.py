"""The run loop: a source that stopped delivering."""

import pytest

from record_keeper.audio.capture import AudioStalled
from record_keeper.catalog.collection import InMemoryCollection
from record_keeper.config import Config
from record_keeper.session import Session
from tests.analysis.test_album import (
    SilentSource,
    _FakeIdentifier,
    dispatcher_with_sink,
)


async def test_stalled_source_aborts_the_run_loop_instead_of_reading_stale_audio() -> (
    None
):
    events, _ = dispatcher_with_sink()
    source = SilentSource(stalled=True)
    session = Session(
        Config(),
        source,
        collection=InMemoryCollection([]),
        identifier=_FakeIdentifier(None),
        events=events,
    )

    with pytest.raises(AudioStalled):
        await session.run()

    assert source.stopped
