from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from now_spinning.analyze.playback_reporter import PlaybackReporter
from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.turntable import (
    IntoPlaying,
    TurntableState,
    TurntableTransition,
)
from now_spinning.clock import utc_now
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification
from now_spinning.playback import (
    Ending,
    IdentifiedAs,
    Lifted,
    PlaybackEnded,
    RecordEnded,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from tests import fakes

MID_TRACK_S = 40.0
TRACK_ALL_BUT_OVER_S = 195.0
TRACK_MS = 200_000
RELEASE = Release(
    discogs_id=1,
    title="Title",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=TRACK_MS),
        Track(position="A2", title="Two", duration_ms=TRACK_MS),
        Track(position="B1", title="Three", duration_ms=TRACK_MS),
    ),
)
FIRST_TRACK = RELEASE.tracks[0]
LAST_TRACK_OF_SIDE = RELEASE.tracks[1]
IDENTIFICATION = Identification(
    title="One",
    artist="Artist",
    release_title="Title",
    fingerprint_id="x",
    duration_ms=TRACK_MS,
    play_offset_ms=0,
    confidence=90,
)


@pytest.mark.parametrize(
    "ending_state", [TurntableState.STOPPED, TurntableState.SILENCE]
)
@pytest.mark.parametrize(
    "track,now,expected",
    [
        (FIRST_TRACK, MID_TRACK_S, False),
        (FIRST_TRACK, TRACK_ALL_BUT_OVER_S, False),
        (LAST_TRACK_OF_SIDE, MID_TRACK_S, False),
        (LAST_TRACK_OF_SIDE, TRACK_ALL_BUT_OVER_S, True),
        (None, TRACK_ALL_BUT_OVER_S, False),
    ],
    ids=["mid-side", "between-tracks", "mid-last-track", "last-track-out", "unknown"],
)
async def test_a_side_is_over_only_where_the_playhead_says_the_side_ran_out(
    track: Track | None, now: float, expected: bool, ending_state: TurntableState
) -> None:
    playback_reporter, sink = await reporting_from(track)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, ending_state), now
    )

    assert side_ended(sink) is expected


async def test_a_track_started_out_of_a_faint_intro_carries_how_long_it_played() -> (
    None
):
    playback_reporter, sink = await reporting_from(None)

    await playback_reporter.report(
        IntoPlaying(TurntableState.SILENCE, music_since=95.5), 100.0
    )

    (started,) = (event for event in sink.received if isinstance(event, TrackStarted))
    assert started.music_played_s == 4.5


async def test_the_run_out_ends_the_side_wherever_the_playhead_sits() -> None:
    playback_reporter, sink = await reporting_from(FIRST_TRACK)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT),
        MID_TRACK_S,
    )

    assert side_ended(sink) is True


async def test_a_gap_that_was_the_end_of_the_side_says_so_without_the_run_out() -> None:
    playback_reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.SILENCE),
        TRACK_ALL_BUT_OVER_S,
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.SILENCE, TurntableState.RUN_OUT),
        205.0,
    )

    assert side_ended(sink) is True


async def test_what_a_track_was_identified_as_does_not_outlast_it() -> None:
    playback_reporter, sink = await reporting_from(None)
    await playback_reporter.report(INTO_PLAYING, 0.0)
    playback_reporter.not_in_collection(NOT_IN_COLLECTION, captured_at=12.0)
    await playback_reporter.report(INTO_SILENCE, MID_TRACK_S)

    await playback_reporter.report(INTO_PLAYING, MID_TRACK_S + 3.0)
    await playback_reporter.report(INTO_SILENCE, MID_TRACK_S + 60.0)

    assert [
        event.identified_as for event in sink.received if isinstance(event, TrackEnded)
    ] == [NOT_IN_COLLECTION, None]


async def test_a_track_found_in_the_collection_ends_without_its_earlier_name() -> None:
    playback_reporter, sink = await reporting_from(FIRST_TRACK)
    playback_reporter.not_in_collection(NOT_IN_COLLECTION, captured_at=12.0)

    await playback_reporter.report_now_playing(MID_TRACK_S)
    await playback_reporter.report(INTO_SILENCE, MID_TRACK_S + 1.0)

    assert track_ended(sink).identified_as is None


NOT_IN_COLLECTION = IdentifiedAs(
    artist="Anarbor", title="You And I", duration_ms=178_000
)
INTO_PLAYING = IntoPlaying(TurntableState.NEEDLE_DOWN, music_since=0.0)
INTO_SILENCE = TurntableTransition(TurntableState.PLAYING, TurntableState.SILENCE)


def side_ended(sink: fakes.FakeSink) -> bool:
    return track_ended(sink).side_ended


def track_ended(sink: fakes.FakeSink) -> TrackEnded:
    endings = [e for e in sink.received if isinstance(e, TrackEnded)]
    assert len(endings) == 1, endings
    return endings[0]


LAST_TRACK_OF_RECORD = RELEASE.tracks[2]


@pytest.mark.parametrize(
    "track,expected",
    [(LAST_TRACK_OF_SIDE, False), (LAST_TRACK_OF_RECORD, True), (None, False)],
    ids=["side-a-out", "side-b-out", "unknown"],
)
async def test_a_record_is_over_only_where_its_last_side_ran_out(
    track: Track | None, expected: bool
) -> None:
    playback_reporter, sink = await reporting_from(track)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert record_ended(sink) is expected
    assert track_ended(sink).record_ended is expected


@pytest.mark.parametrize(
    "track,expected",
    [(LAST_TRACK_OF_SIDE, False), (LAST_TRACK_OF_RECORD, True), (None, False)],
    ids=["side-a-out", "side-b-out", "unknown"],
)
async def test_a_run_out_before_the_listed_end_ends_the_record_in_both_events(
    track: Track | None, expected: bool
) -> None:
    playback_reporter, sink = await reporting_from(track)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT),
        MID_TRACK_S,
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.RUN_OUT, TurntableState.STOPPED),
        TRACK_ALL_BUT_OVER_S,
    )

    assert track_ended(sink).record_ended is expected
    assert record_ended(sink) is expected


async def test_a_lift_mid_track_on_the_last_side_ends_no_record() -> None:
    playback_reporter, sink = await reporting_from(LAST_TRACK_OF_RECORD)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.STOPPED), MID_TRACK_S
    )

    assert not track_ended(sink).record_ended
    assert ended(sink) == Lifted()


async def test_an_observation_is_believed_over_a_playhead_that_has_moved() -> None:
    event_dispatcher, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=LAST_TRACK_OF_RECORD, title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=0.0,
    )
    playback_reporter = PlaybackReporter(event_dispatcher, playhead, wall_clock=utc_now)
    await playback_reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await playback_reporter.report(
        IntoPlaying(TurntableState.NEEDLE_DOWN, music_since=0.0), 0.0
    )
    stamped = playback_reporter.stamp(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    playhead.reset()
    await playback_reporter.emit(stamped)

    assert record_ended(sink) is True


def record_ended(sink: fakes.FakeSink) -> bool:
    endings = [e for e in sink.received if isinstance(e, PlaybackEnded)]
    assert len(endings) == 1, endings
    return isinstance(endings[0].ending, RecordEnded)


async def test_the_needle_lifting_ends_playback_once_however_it_got_there() -> None:
    playback_reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT),
        TRACK_ALL_BUT_OVER_S,
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.RUN_OUT, TurntableState.IDLE), 210.0
    )

    assert [kind for kind, _ in sink.sent] == ["track_ended", "playback_ended"]


async def test_an_ending_says_which_record_and_side_it_was_of() -> None:
    playback_reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert ended(sink) == SideEnded(release=RELEASE.info(), side="A")


async def test_a_finished_record_ends_as_the_record() -> None:
    playback_reporter, sink = await reporting_from(LAST_TRACK_OF_RECORD)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert ended(sink) == RecordEnded(release=RELEASE.info(), side="B")


async def test_a_needle_lifted_mid_side_ends_as_a_lift() -> None:
    playback_reporter, sink = await reporting_from(FIRST_TRACK)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.STOPPED), MID_TRACK_S
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.STOPPED, TurntableState.IDLE),
        MID_TRACK_S + 8,
    )

    assert ended(sink) == Lifted()


async def test_a_record_told_after_playback_ended_is_not_the_next_playbacks() -> None:
    event_dispatcher, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    playback_reporter = PlaybackReporter(event_dispatcher, playhead, wall_clock=utc_now)
    await playback_reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.NEEDLE_DOWN, TurntableState.IDLE), 5.0
    )
    playhead.seed(
        Readings(Reading(release=RELEASE, track=FIRST_TRACK, title_similarity=0.9)),
        IDENTIFICATION,
        now=0.0,
    )
    await playback_reporter.report_now_playing(6.0)
    playhead.reset()
    sink.received.clear()

    await playback_reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 10.0
    )
    await playback_reporter.report(
        IntoPlaying(TurntableState.NEEDLE_DOWN, music_since=10.0), 10.0
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT), 200.0
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.RUN_OUT, TurntableState.IDLE), 220.0
    )

    assert ended(sink) == Lifted()


async def test_an_ending_says_when_its_playback_began() -> None:
    began_at = datetime(2026, 8, 8, 20, tzinfo=UTC)
    wall_clock = [began_at]
    playback_reporter, sink = await reporting_from(
        FIRST_TRACK, wall_clock=lambda: wall_clock[0]
    )
    wall_clock[0] = began_at + timedelta(minutes=20)

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE), 1_200.0
    )

    assert fakes.playback_ended_of(sink).started_at == began_at


async def test_a_held_resume_reports_the_offset_as_of_when_the_music_came_back() -> (
    None
):
    playback_reporter, sink = await reporting_from(FIRST_TRACK)
    resumed_at = 100.0
    stamped = playback_reporter.stamp(
        IntoPlaying(TurntableState.SILENCE, music_since=resumed_at), resumed_at
    )

    await playback_reporter.emit(stamped)

    (identified,) = [e for e in sink.received if isinstance(e, TrackIdentified)]
    assert identified.now_playing.play_offset_ms == 100_000


async def reporting_from(
    track: Track | None, *, wall_clock: Callable[[], datetime] = utc_now
) -> tuple[PlaybackReporter, fakes.FakeSink]:
    event_dispatcher, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    if track is not None:
        playhead.seed(
            Readings(Reading(release=RELEASE, track=track, title_similarity=0.9)),
            IDENTIFICATION,
            now=0.0,
        )
    playback_reporter = PlaybackReporter(
        event_dispatcher, playhead, wall_clock=wall_clock
    )
    await playback_reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await playback_reporter.report(
        IntoPlaying(TurntableState.NEEDLE_DOWN, music_since=0.0), 0.0
    )
    sink.sent.clear()
    sink.received.clear()
    return playback_reporter, sink


async def test_a_snapshot_of_an_unsettled_playhead_says_so() -> None:
    event_dispatcher, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    twin = Release(discogs_id=2, title="Twin", artist="Artist", tracks=RELEASE.tracks)
    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=FIRST_TRACK, title_similarity=0.9),
            (Reading(release=twin, track=twin.tracks[0], title_similarity=0.9),),
        ),
        IDENTIFICATION,
        now=0.0,
    )
    playback_reporter = PlaybackReporter(event_dispatcher, playhead, wall_clock=utc_now)

    await playback_reporter.report_now_playing(10.0)

    (identified,) = [e for e in sink.received if isinstance(e, TrackIdentified)]
    assert not identified.now_playing.settled


async def test_an_ending_says_whether_the_record_was_settled() -> None:
    event_dispatcher, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    twin = Release(discogs_id=2, title="Twin", artist="Artist", tracks=RELEASE.tracks)
    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=LAST_TRACK_OF_SIDE, title_similarity=0.9),
            (Reading(release=twin, track=twin.tracks[1], title_similarity=0.9),),
        ),
        IDENTIFICATION,
        now=0.0,
    )
    playback_reporter = PlaybackReporter(event_dispatcher, playhead, wall_clock=utc_now)
    await playback_reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await playback_reporter.report(
        IntoPlaying(TurntableState.NEEDLE_DOWN, music_since=0.0), 0.0
    )

    await playback_reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert ended(sink) == SideEnded(release=RELEASE.info(), side="A", settled=False)


def ended(sink: fakes.FakeSink) -> Ending:
    return fakes.playback_ended_of(sink).ending
