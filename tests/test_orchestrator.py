"""The run loop: a source that stopped delivering, and one dropping blocks."""

import json

import pytest

from record_keeper import journal
from record_keeper.audio.capture import AudioStalled
from record_keeper.config import Config
from record_keeper.notify.events import EventDispatcher
from record_keeper.orchestrator import Orchestrator
from tests.events.test_album import SilentSource, dispatcher_with_sink


async def test_stalled_source_aborts_the_run_loop_instead_of_reading_stale_audio():
    events, _ = dispatcher_with_sink()
    source = SilentSource(stalled=True)
    orchestrator = Orchestrator(
        Config(), source, collection=None, acr=None, events=events
    )

    with pytest.raises(AudioStalled):
        await orchestrator.run()

    assert source.stopped


# -- a capture interface dropping blocks ----------------------------------------


class _DroppingSource(SilentSource):
    def __init__(self):
        super().__init__(stalled=False)
        self.overruns = 0


def journaled_overruns(tmp_path) -> list[dict]:
    journal.close()
    return [
        json.loads(line)
        for line in (tmp_path / "session.jsonl").read_text().splitlines()
        if json.loads(line)["kind"] == "audio.overruns"
    ]


def overrun_orchestrator(tmp_path, source):
    journal.configure(tmp_path / "session.jsonl")
    return Orchestrator(
        Config(), source, collection=None, acr=None, events=EventDispatcher([])
    )


def test_dropped_blocks_are_journaled_as_the_count_grows(tmp_path):
    source = _DroppingSource()
    orchestrator = overrun_orchestrator(tmp_path, source)

    source.overruns = 3
    orchestrator._report_overruns(now=100.0)
    source.overruns = 5
    orchestrator._report_overruns(now=120.0)  # inside the reporting interval
    orchestrator._report_overruns(now=200.0)

    reported = journaled_overruns(tmp_path)
    assert [(r["total"], r["since_last"]) for r in reported] == [(3, 3), (5, 2)]


def test_a_healthy_interface_journals_nothing(tmp_path):
    orchestrator = overrun_orchestrator(tmp_path, _DroppingSource())

    orchestrator._report_overruns(now=100.0)
    orchestrator._report_overruns(now=500.0)

    assert journaled_overruns(tmp_path) == []
