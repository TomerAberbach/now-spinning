"""Turning states into what the sinks are told, and when a side is over."""

import pytest

from record_keeper.analysis.reporting import PlaybackReporter
from record_keeper.analysis.tracker import Tracker
from record_keeper.analysis.turntable import State, Transition
from record_keeper.catalog.collection import Match
from record_keeper.catalog.release import Release, Track
from record_keeper.identify.identification import Identification
from record_keeper.playback import TrackEnded
from tests import fakes

TRACK_MS = 200_000
RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", index=1, title="One", duration_ms=TRACK_MS),
        Track(position="A2", index=2, title="Two", duration_ms=TRACK_MS),
        Track(position="B1", index=3, title="Three", duration_ms=TRACK_MS),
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
    score=90,
)


async def reporting_from(
    track: Track | None,
) -> tuple[PlaybackReporter, fakes.FakeSink]:
    """A reporter with a track open, reached the way a session reaches it.

    ``track`` is where the playhead sits; None is the record nothing
    identified, which leaves the playhead empty as a live session would.
    """
    events, sink = fakes.dispatcher_with_sink()
    tracker = Tracker()
    if track is not None:
        tracker.seed(Match(release=RELEASE, track=track, score=0.9), IDENT, now=0.0)
    reporter = PlaybackReporter(events, tracker)
    await reporter.report(Transition(State.IDLE, State.NEEDLE_DOWN), 0.0)
    await reporter.report(Transition(State.NEEDLE_DOWN, State.PLAYING), 0.0)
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


@pytest.mark.parametrize("ending", [State.STOPPED, State.SILENCE])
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
    track: Track | None, now: float, expected: bool, ending: State
) -> None:
    """A stop is a lifted needle and a silence is a gap, and neither is the end
    of a side on its own: where the playhead sits is what tells them apart."""
    reporter, sink = await reporting_from(track)

    await reporter.report(Transition(State.PLAYING, ending), now)

    assert side_ended(sink) is expected


async def test_the_run_out_groove_ends_the_side_wherever_the_playhead_sits() -> None:
    """The needle only reaches a run-out by playing off the last track, so the
    state says so itself rather than asking."""
    reporter, sink = await reporting_from(FIRST_TRACK)

    await reporter.report(Transition(State.PLAYING, State.RUN_OUT_GROOVE), MID_TRACK_S)

    assert side_ended(sink) is True


async def test_a_gap_that_was_the_end_of_the_side_says_so_without_the_run_out() -> None:
    """The gap into the run-out ends the track, so a run-out confirmed after it
    has no ending left to carry — and a side that reported nothing there would
    report nothing at all."""
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await reporter.report(
        Transition(State.PLAYING, State.SILENCE), TRACK_ALL_BUT_OVER_S
    )
    await reporter.report(Transition(State.SILENCE, State.RUN_OUT_GROOVE), 205.0)

    assert side_ended(sink) is True


async def test_the_needle_lifting_ends_playback_once_however_it_got_there() -> None:
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE)

    await reporter.report(
        Transition(State.PLAYING, State.RUN_OUT_GROOVE), TRACK_ALL_BUT_OVER_S
    )
    await reporter.report(Transition(State.RUN_OUT_GROOVE, State.IDLE), 210.0)

    assert [kind for kind, _ in sink.sent] == ["track_ended", "playback_ended"]
