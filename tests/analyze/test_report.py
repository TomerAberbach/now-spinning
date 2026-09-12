"""Turning states into what the sinks are told, and when a side is over."""

import asyncio
from datetime import datetime

import pytest

from now_spinning.analyze.playhead import Playhead
from now_spinning.analyze.report import PlaybackReporter
from now_spinning.analyze.turntable import TurntableState, TurntableTransition
from now_spinning.collection.collection import Match, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification
from now_spinning.notify.facts import FactFinder
from now_spinning.notify.recommend import Recommender
from now_spinning.playback import (
    Ending,
    Fact,
    Lifted,
    PlaybackEnded,
    RecordEnded,
    SideEnded,
    Suggested,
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
    track: Track | None, fact_finder: FactFinder | None = None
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
    reporter = PlaybackReporter(events, playhead, fact_finder=fact_finder)
    await reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await reporter.report(
        TurntableTransition(TurntableState.NEEDLE_DOWN, TurntableState.PLAYING), 0.0
    )
    sink.sent.clear()
    sink.received.clear()
    return reporter, sink


async def closed(reporter: PlaybackReporter) -> None:
    """Close the reporter, which is where an ending still being asked
    about is waited for, the way the album's own exit does."""
    await reporter.__aexit__(None, None, None)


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
    has no ending left to carry — and a side that reported nothing there would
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
    await closed(reporter)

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
    reporter = PlaybackReporter(events, playhead)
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
    await closed(reporter)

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
    await closed(reporter)

    assert [kind for kind, _ in sink.sent] == ["track_ended", "playback_ended"]


class ScriptedRecommender(Recommender):
    """Answers with one record, and records what it was asked."""

    def __init__(self, answer: Suggested | None = None) -> None:
        self.answer = answer
        self.asked: list[int | None] = []

    async def suggest(self, after: int | None, at: datetime) -> Suggested | None:
        self.asked.append(after)
        return self.answer


PLAY_NEXT = Suggested(
    artist="Chet Baker",
    title="Chet Baker Sings",
    discogs_release_id=2,
    cover_image=None,
    shared=("Jazz",),
)


class ScriptedFactFinder(FactFinder):
    """Answers with one fact, and records the side it was asked about."""

    def __init__(self, answer: Fact | None = None) -> None:
        self.answer = answer
        self.asked: list[tuple[int | None, str]] = []

    async def find(
        self, release_id: int | None, side: str, at: datetime | None = None
    ) -> Fact | None:
        self.asked.append((release_id, side))
        return self.answer


SIDE_FACT = Fact(
    text="Side B holds the longest track on the record, at 17:29",
    shape="long_track_ahead",
    group="ahead",
)


async def ending_a_record(
    track: Track,
    recommender: Recommender,
    fact_finder: FactFinder | None = None,
) -> tuple[PlaybackReporter, fakes.FakeSink]:
    events, sink = fakes.dispatcher_with_sink()
    playhead = Playhead()
    playhead.seed(
        Readings(Match(release=RELEASE, track=track, similarity=0.9)), IDENT, now=0.0
    )
    reporter = PlaybackReporter(
        events, playhead, recommender=recommender, fact_finder=fact_finder
    )
    await reporter.report(
        TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN), 0.0
    )
    await reporter.report(
        TurntableTransition(TurntableState.NEEDLE_DOWN, TurntableState.PLAYING), 0.0
    )
    sink.sent.clear()
    sink.received.clear()
    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )
    await closed(reporter)
    return reporter, sink


def ended(sink: fakes.FakeSink) -> Ending:
    (event,) = [e for e in sink.received if isinstance(e, PlaybackEnded)]
    return event.ending


async def test_a_finished_record_is_reported_with_what_to_play_next() -> None:
    """It rides on the ending rather than arriving as an event of its own, so
    every sink has it without a sink having to produce events. The playhead is
    reset before the ending is reported, so the record the suggestion answers
    is the one the reporter remembers rather than the one it could ask for."""
    recommender = ScriptedRecommender(PLAY_NEXT)

    _, sink = await ending_a_record(LAST_TRACK_OF_RECORD, recommender)

    assert ended(sink) == RecordEnded(play_next=PLAY_NEXT)
    assert recommender.asked == [RELEASE.discogs_id]


async def test_a_side_ending_asks_for_nothing() -> None:
    """A side has no suggestion to make, and a session with no fact finder has
    no fact, so the ending is bare."""
    recommender = ScriptedRecommender(PLAY_NEXT)

    _, sink = await ending_a_record(LAST_TRACK_OF_SIDE, recommender)

    assert recommender.asked == []
    assert ended(sink) == SideEnded()


async def test_a_side_ending_is_reported_with_a_fact_about_the_record() -> None:
    """It rides on the ending for the same reason a suggestion does, and a side
    that will be flipped is still worth one, unlike a suggestion, which only a
    finished record earns."""
    finder = ScriptedFactFinder(SIDE_FACT)

    _, sink = await ending_a_record(LAST_TRACK_OF_SIDE, ScriptedRecommender(), finder)

    assert ended(sink) == SideEnded(fact=SIDE_FACT)
    assert finder.asked == [(RELEASE.discogs_id, LAST_TRACK_OF_SIDE.side)]


async def test_a_finished_record_is_worth_a_fact_too() -> None:
    finder = ScriptedFactFinder(SIDE_FACT)

    _, sink = await ending_a_record(
        LAST_TRACK_OF_RECORD, ScriptedRecommender(PLAY_NEXT), finder
    )

    assert ended(sink) == RecordEnded(fact=SIDE_FACT, play_next=PLAY_NEXT)


async def test_a_needle_lifted_mid_side_asks_for_no_fact() -> None:
    """The side it would be about is mostly tracks that never played, and
    a sink draws an ending with a fact as the side's end."""
    finder = ScriptedFactFinder(SIDE_FACT)
    reporter, sink = await reporting_from(FIRST_TRACK, fact_finder=finder)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.STOPPED), MID_TRACK_S
    )
    await reporter.report(
        TurntableTransition(TurntableState.STOPPED, TurntableState.IDLE),
        MID_TRACK_S + 8,
    )

    assert finder.asked == []
    assert ended(sink) == Lifted()


async def test_a_side_ending_confirmed_by_the_run_out_still_earns_its_fact() -> None:
    """The track ends at the gap and the playback ends at idle, states apart,
    and what the playhead answered in between must not decide it."""
    finder = ScriptedFactFinder(SIDE_FACT)
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE, fact_finder=finder)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.SILENCE),
        TRACK_ALL_BUT_OVER_S,
    )
    await reporter.report(
        TurntableTransition(TurntableState.SILENCE, TurntableState.RUN_OUT_GROOVE),
        205.0,
    )
    await reporter.report(
        TurntableTransition(TurntableState.RUN_OUT_GROOVE, TurntableState.STOPPED),
        215.0,
    )
    await reporter.report(
        TurntableTransition(TurntableState.STOPPED, TurntableState.IDLE), 225.0
    )
    await closed(reporter)

    assert ended(sink) == SideEnded(fact=SIDE_FACT)


class SlowFactFinder(FactFinder):
    """Answers once it is let, the way a read of the archive takes its time."""

    def __init__(self, answer: Fact) -> None:
        self.answer = answer
        self.let = asyncio.Event()

    async def find(
        self, release_id: int | None, side: str, at: datetime | None = None
    ) -> Fact | None:
        await self.let.wait()
        return self.answer


async def test_the_step_is_not_held_up_while_the_ending_is_asked_about() -> None:
    """The fact is a read of the archive, and the record is off the platter
    while it is read: the transition returns and the ending goes out once
    the answer is in."""
    finder = SlowFactFinder(SIDE_FACT)
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE, fact_finder=finder)

    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    assert [kind for kind, _ in sink.sent] == ["track_ended"]
    finder.let.set()
    await closed(reporter)
    assert ended(sink) == SideEnded(fact=SIDE_FACT)


async def test_the_next_playback_waits_for_the_ending_before_it() -> None:
    """The sinks hear the ending before the needle drop that follows it,
    however long the archive took to answer."""
    finder = SlowFactFinder(SIDE_FACT)
    reporter, sink = await reporting_from(LAST_TRACK_OF_SIDE, fact_finder=finder)
    await reporter.report(
        TurntableTransition(TurntableState.PLAYING, TurntableState.IDLE),
        TRACK_ALL_BUT_OVER_S,
    )

    drop = asyncio.ensure_future(
        reporter.report(
            TurntableTransition(TurntableState.IDLE, TurntableState.NEEDLE_DOWN),
            240.0,
        )
    )
    await asyncio.sleep(0)
    assert [kind for kind, _ in sink.sent] == ["track_ended"]
    finder.let.set()
    await drop

    assert [kind for kind, _ in sink.sent] == [
        "track_ended",
        "playback_ended",
        "playback_started",
    ]
