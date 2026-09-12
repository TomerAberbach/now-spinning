"""Turning states into what the sinks are told, and when a side is over."""

from datetime import UTC, datetime

import pytest

from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.report import PlaybackReporter
from now_spinning.analyze.turntable import TurntableState, TurntableTransition
from now_spinning.collection.collection import Match, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification
from now_spinning.playback import (
    Ending,
    Lifted,
    PlaybackEnded,
    RecordEnded,
    SideEnded,
    TrackEnded,
)
from tests import fakes

TRACK_MS = 200_000
RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=TRACK_MS),
        Track(position="A2", title="Two", duration_ms=TRACK_MS),
        Track(position="B1", title="Three", duration_ms=TRACK_MS),
    ),
)
FIRST_TRACK = RELEASE.tracks[0]
LAST_TRACK_OF_SIDE = RELEASE.tracks[1]
IDENT = Identification(
    title="One",
    artist="Artist",
    album="Album",
    fingerprint_id="x",
    duration_ms=TRACK_MS,
    play_offset_ms=0,
    confidence=90,
)


async def reporting_from(
    track: Track | None,
) -> tuple[PlaybackReporter, fakes.FakeSink]:
    """A reporter with a track open, reached the way a session reaches it.

    ``track`` is where the playhead sits; None is the record nothing
    identified, which leaves the playhead empty as a live session would.
    """
    events, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    if track is not None:
        playhead.seed(
            Readings(Match(release=RELEASE, track=track, similarity=0.9)),
            IDENT,
            now=0.0,
        )
    reporter = PlaybackReporter(events, playhead, wall_clock=lambda: datetime.now(UTC))
    await reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await reporter.report(
        TurntableTransition(TurntableState.NEEDLE_DOWN, TurntableState.PLAYING), 0.0
    )
    sink.sent.clear()
    sink.received.clear()
    return reporter, sink


def side_ended(sink: fakes.FakeSink) -> bool:
    """Whether the one track ending the sink saw called the side over."""
    endings = [e for e in sink.received if isinstance(e, TrackEnded)]
    assert len(endings) == 1, endings
    return endings[0].side_ended


MID_TRACK_S = 40.0
TRACK_ALL_BUT_OVER_S = 195.0


@pytest.mark.parametrize("ending", [TurntableState.STOPPED, TurntableState.SILENCE])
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
    track: Track | None, now: float, expected: bool, ending: TurntableState
) -> None:
    """A stop is a lifted needle and a silence is a gap, and neither is the end
    of a side on its own: where the playhead sits is what tells them apart."""
    reporter, sink = await reporting_from(track)

    await reporter.report(TurntableTransition(TurntableState.PLAYING, ending), now)

    assert side_ended(sink) is expected


async def test_the_run_out_groove_ends_the_side_wherever_the_playhead_sits() -> None:
    """The needle only reaches a run-out by playing off the last track, so the
    state says so itself rather than asking."""
    reporter, sink = await reporting_from(FIRST_TRACK)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT_GROOVE),
        MID_TRACK_S,
    )

    assert side_ended(sink) is True


async def test_a_gap_that_was_the_end_of_the_side_says_so_without_the_run_out() -> None:
    """The gap into the run-out ends the track, so a run-out confirmed after it
    has no ending left to report, and a side that reported nothing there would
    report nothing at all."""
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.SILENCE),
        TRACK_ALL_BUT_OVER_S,
    )
    await reporter.report(
        TurntableTransition(TurntableState.SILENCE, TurntableState.RUN_OUT_GROOVE),
        205.0,
    )

    assert side_ended(sink) is True


def record_ended(sink: fakes.FakeSink) -> bool:
    """Whether the one playback ending the sink saw called the record over."""
    endings = [e for e in sink.received if isinstance(e, PlaybackEnded)]
    assert len(endings) == 1, endings
    return isinstance(endings[0].ending, RecordEnded)


LAST_TRACK_OF_RECORD = RELEASE.tracks[2]


@pytest.mark.parametrize(
    "track,expected",
    [(LAST_TRACK_OF_SIDE, False), (LAST_TRACK_OF_RECORD, True), (None, False)],
    ids=["side-a-out", "side-b-out", "unknown"],
)
async def test_a_record_is_over_only_where_its_last_side_ran_out(
    track: Track | None, expected: bool
) -> None:
    """The needle lifting after side A is a flip, and after side B is the end
    of the record. Only the tracklist tells the two apart."""
    reporter, sink = await reporting_from(track)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert record_ended(sink) is expected


async def test_an_observation_is_believed_over_a_playhead_that_has_moved() -> None:
    """The album stamps the transition before it resets the playhead, so what
    the stamp recorded stands where asking again would answer no."""
    events, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    playhead.seed(
        Readings(Match(release=RELEASE, track=LAST_TRACK_OF_RECORD, similarity=0.9)),
        IDENT,
        now=0.0,
    )
    reporter = PlaybackReporter(events, playhead, wall_clock=lambda: datetime.now(UTC))
    await reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await reporter.report(
        TurntableTransition(TurntableState.NEEDLE_DOWN, TurntableState.PLAYING), 0.0
    )
    observed = reporter.observe(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    # The record is forgotten, so the playhead itself would now answer no.
    playhead.reset()
    await reporter.emit(observed, TRACK_ALL_BUT_OVER_S)

    assert record_ended(sink) is True


async def test_the_needle_lifting_ends_playback_once_however_it_got_there() -> None:
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.RUN_OUT_GROOVE),
        TRACK_ALL_BUT_OVER_S,
    )
    await reporter.report(
        TurntableTransition(TurntableState.RUN_OUT_GROOVE, TurntableState.IDLE), 210.0
    )

    assert [kind for kind, _ in sink.sent] == ["track_ended", "playback_ended"]


def ended(sink: fakes.FakeSink) -> Ending:
    (event,) = [e for e in sink.received if isinstance(e, PlaybackEnded)]
    return event.ending


async def test_an_ending_says_which_record_and_side_it_was_of() -> None:
    """The playhead is reset before the ending is reported, so the record
    the ending is about is what the reporter remembers rather than what it
    could ask for. What the ending is worth beyond that is filled in on the
    way to the sinks, and it needs that much to ask."""
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert ended(sink) == SideEnded(release_id=RELEASE.discogs_id, side="A")


async def test_a_finished_record_ends_as_the_record() -> None:
    reporter, sink = await reporting_from(LAST_TRACK_OF_RECORD)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert ended(sink) == RecordEnded(release_id=RELEASE.discogs_id, side="B")


async def test_a_needle_lifted_mid_side_ends_as_a_lift() -> None:
    """The side it would be about is mostly tracks that never played, and
    a sink draws an ending with a fact as the side's end."""
    reporter, sink = await reporting_from(FIRST_TRACK)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.STOPPED), MID_TRACK_S
    )
    await reporter.report(
        TurntableTransition(TurntableState.STOPPED, TurntableState.IDLE),
        MID_TRACK_S + 8,
    )

    assert ended(sink) == Lifted()
