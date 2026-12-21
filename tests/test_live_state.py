from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from now_spinning import journal
from now_spinning.journal import entries
from now_spinning.journal.entries import Elapsed, Entry
from now_spinning.live_state import (
    AudioState,
    BetweenTracks,
    IdentifyProgress,
    LevelBatch,
    LiveObserver,
    LiveState,
    NothingPlaying,
    Playing,
    RecordOver,
    SideOver,
    TrackPlaying,
    Unidentified,
    Unowned,
    after,
    encoded,
    playing_after,
)
from now_spinning.notify.live import LiveSink
from now_spinning.playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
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
            AudioState(
                level_dbfs=-30.0,
                floor_dbfs=-80.0,
                levels=(LevelBatch(100, (-40.0, -30.0)),),
            ),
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


NOW = datetime(2026, 10, 12, 20, 0, tzinfo=UTC)
RELEASE = ReleaseInfo(
    discogs_id=1, artist="Miles Davis", title="Kind of Blue", cover_image=None
)
TRACK = TrackInfo(
    side="A", position="A3", index=3, title="Blue in Green", duration_ms=337_000
)
SNAPSHOT = NowPlayingSnapshot(
    release=RELEASE,
    track=TRACK,
    play_offset_ms=90_000,
    fingerprint_id="f",
    title_similarity=1.0,
    next_track=None,
)
TRACK_PLAYING = TrackPlaying(SNAPSHOT, NOW - timedelta(seconds=90))
SIDE_ENDED = SideEnded(RELEASE, "A")
RECORD_ENDED = RecordEnded(RELEASE, "B")


@pytest.mark.parametrize(
    "before, event, playing",
    [
        (NothingPlaying(), PlaybackStarted(NOW), Unidentified()),
        (NothingPlaying(), TrackIdentified(NOW, SNAPSHOT), TRACK_PLAYING),
        (TRACK_PLAYING, TrackEnded(NOW), BetweenTracks(SNAPSHOT, side_ended=False)),
        (
            Unidentified(),
            TrackEnded(NOW, side_ended=True),
            BetweenTracks(None, side_ended=True),
        ),
        (
            TRACK_PLAYING,
            PlaybackEnded(NOW, SIDE_ENDED, started_at=NOW),
            SideOver(SIDE_ENDED),
        ),
        (
            TRACK_PLAYING,
            PlaybackEnded(NOW, RECORD_ENDED, started_at=NOW),
            RecordOver(RECORD_ENDED),
        ),
        (TRACK_PLAYING, PlaybackEnded(NOW, started_at=NOW), NothingPlaying()),
    ],
    ids=[
        "needle down",
        "identified",
        "a gap",
        "an unnamed side's end",
        "side ended",
        "record ended",
        "lifted",
    ],
)
def test_what_is_playing_follows_the_events(
    before: Playing, event: PlaybackEvent, playing: Playing
) -> None:
    assert playing_after(before, event) == playing


async def test_an_event_handled_by_the_sink_reaches_a_watcher() -> None:
    async with LiveObserver() as live_observer:
        states = live_observer.watch()
        await anext(states)
        await LiveSink(live_observer).handle(TrackIdentified(NOW, SNAPSHOT))

        assert (await anext(states)).playing == TRACK_PLAYING


def test_the_encoded_state_is_what_json_holds() -> None:
    playing = encoded(LiveState(playing=TRACK_PLAYING))["playing"]

    assert playing["kind"] == "track"
    assert playing["started_at"] == "2026-10-12T19:58:30Z"
    assert playing["now_playing"]["track"]["title"] == "Blue in Green"


def test_an_unowned_record_is_named_until_the_next_attempt() -> None:
    asked = after(LiveState(), UNOWNED)

    again = after(asked, ASKED_AGAIN)

    assert asked.audio.not_in_collection == Unowned("Sault", "Wildfires")
    assert again.audio.not_in_collection is None


def test_an_unowned_record_identified_below_min_confidence_is_not_named() -> None:
    asked = after(LiveState(), replace(UNOWNED, low_confidence=True))

    assert asked.audio.not_in_collection is None


def test_a_failed_late_attempt_leaves_the_track_shown_as_given_up_on() -> None:
    gave_up = after(after(LiveState(), UNOWNED), entries.IdentifyGaveUp(attempts=6))

    asked_late = after(gave_up, replace(ASKED_AGAIN, late=True))
    failed = after(asked_late, entries.IdentifyUnrecognized(attempt=7))

    assert failed == gave_up


def test_an_unowned_record_is_still_named_after_the_attempts_run_out() -> None:
    asked = after(LiveState(), UNOWNED)

    gave_up = after(asked, entries.IdentifyGaveUp(attempts=5))

    assert gave_up.audio.identify is IdentifyProgress.GAVE_UP
    assert gave_up.audio.not_in_collection == Unowned("Sault", "Wildfires")


UNOWNED = entries.IdentifyNotInCollection(artist="Sault", title="Wildfires")
ASKED_AGAIN = entries.IdentifyRequest(
    attempt=2,
    seconds=1.0,
    clip_start_t=Elapsed(0.0),
    clip_end_t=Elapsed(1.0),
    bytes=1,
)


def test_the_levels_kept_cover_the_last_minute() -> None:
    state = LiveState()
    for level in (-60.0, -50.0, -40.0):
        state = after(state, entries.Levels(block_ms=15_000, dbfs=(level, level)))

    assert state.audio.levels == (
        LevelBatch(15_000, (-50.0, -50.0)),
        LevelBatch(15_000, (-40.0, -40.0)),
    )
