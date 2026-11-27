from __future__ import annotations

import pytest

from now_spinning import journal
from now_spinning.journal import entries
from now_spinning.journal.entries import Entry
from now_spinning.live_state import (
    AudioState,
    IdentifyProgress,
    LiveObserver,
    LiveState,
    after,
)
from now_spinning.thread import to_thread


def transitioned(to_state: str) -> Entry:
    return entries.TurntableTransitioned(
        from_state="idle", to_state=to_state, level_dbfs=-30.0, floor=-80.0, rule="r"
    )


@pytest.mark.parametrize(
    "entry, audio",
    [
        (
            transitioned("playing"),
            AudioState(turntable="playing", level_dbfs=-30.0, floor_dbfs=-80.0),
        ),
        (
            entries.Levels(block_ms=100, dbfs=(-40.0, -30.0), floor=-80.0),
            AudioState(level_dbfs=-30.0, floor_dbfs=-80.0),
        ),
        (
            entries.IdentifyUnrecognized(attempt=1),
            AudioState(identify=IdentifyProgress.UNRECOGNIZED),
        ),
        (
            entries.IdentifyGaveUp(attempts=3),
            AudioState(identify=IdentifyProgress.GAVE_UP),
        ),
        (entries.IdentifyScheduled(reason="r", delay_s=1.0), AudioState()),
        (entries.EinkSlept(), AudioState()),
    ],
    ids=[
        "a transition",
        "levels",
        "unrecognized",
        "gave up",
        "nothing asked",
        "another entry",
    ],
)
def test_the_audio_state_follows_the_entries(entry: Entry, audio: AudioState) -> None:
    assert after(LiveState(), entry) == LiveState(audio)


def test_the_return_to_idle_forgets_the_playbacks_identify() -> None:
    playing = LiveState(
        AudioState(turntable="run_out", identify=IdentifyProgress.ACCEPTED)
    )

    assert after(playing, transitioned("idle")).audio.identify is None


@pytest.mark.parametrize(
    "entry",
    [
        transitioned("silence"),
        entries.IdentifyScheduled(reason="r", delay_s=1.0),
        entries.IdentifyReturned(recognized=False, latency_ms=1, raw={}),
        entries.OffloadStale(task="identify", reason="moved"),
    ],
    ids=["a gap", "the next scheduled", "nothing recognized", "stale"],
)
def test_a_call_still_out_when_another_thing_happens_went_unanswered(
    entry: Entry,
) -> None:
    asking = LiveState(AudioState(identify=IdentifyProgress.ASKING))

    assert after(asking, entry).audio.identify is IdentifyProgress.NO_ANSWER


async def test_an_entry_written_on_a_thread_with_no_files_reaches_a_watcher() -> None:
    async with LiveObserver() as live_observer:
        states = live_observer.watch()
        first = await anext(states)
        await to_thread(journal.write, transitioned("playing"))
        second = await anext(states)
        await states.aclose()

    assert (first.audio.turntable, second.audio.turntable) == ("idle", "playing")


async def test_an_unchanged_state_is_repeated_every_heartbeat() -> None:
    async with LiveObserver(heartbeat_s=0.01) as live_observer:
        states = live_observer.watch()

        assert [await anext(states), await anext(states)] == [LiveState()] * 2


async def test_a_live_state_exited_stops_observing() -> None:
    async with LiveObserver() as live_observer:
        pass

    journal.write(transitioned("playing"))

    assert await anext(live_observer.watch()) == LiveState()
