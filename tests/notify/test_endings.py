"""What an ending is worth is filled in on its way out, holding what follows."""

import asyncio
from datetime import UTC, datetime

from now_spinning.notify.endings import EndingEnricher
from now_spinning.notify.facts import FactFinder
from now_spinning.notify.recommend import Recommender
from now_spinning.notify.sinks import EventDispatcher
from now_spinning.playback import (
    Ending,
    Fact,
    Lifted,
    PlaybackEnded,
    PlaybackStarted,
    RecordEnded,
    SideEnded,
    Suggested,
)
from tests import fakes

AT = datetime(2026, 1, 1, tzinfo=UTC)
RELEASE_ID = 1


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


class BrokenFactFinder(FactFinder):
    async def find(
        self, release_id: int | None, side: str, at: datetime | None = None
    ) -> Fact | None:
        raise RuntimeError("the archive is unreadable")


SIDE_FACT = Fact(
    text="Side B holds the longest track on the record, at 17:29",
    shape="long_track_ahead",
    group="ahead",
)


def dispatching_through(
    fact_finder: FactFinder | None = None, recommender: Recommender | None = None
) -> tuple[EventDispatcher, fakes.FakeSink]:
    sink = fakes.FakeSink()
    enrich = EndingEnricher(fact_finder=fact_finder, recommender=recommender)
    return EventDispatcher([sink], enrich=enrich), sink


async def ending_with(
    ending: Ending,
    fact_finder: FactFinder | None = None,
    recommender: Recommender | None = None,
) -> Ending:
    events, sink = dispatching_through(fact_finder, recommender)
    await events.dispatch(PlaybackEnded(occurred_at=AT, ending=ending))
    await events.drain()
    return ended(sink)


def ended(sink: fakes.FakeSink) -> Ending:
    (event,) = [e for e in sink.received if isinstance(e, PlaybackEnded)]
    return event.ending


async def test_a_finished_record_is_reported_with_what_to_play_next() -> None:
    """It rides on the ending rather than arriving as an event of its own, so
    every sink has it without a sink having to produce events."""
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(
        RecordEnded(release_id=RELEASE_ID, side="B"), recommender=recommender
    )

    assert ending == RecordEnded(
        release_id=RELEASE_ID, side="B", play_next=PLAY_NEXT
    )
    assert recommender.asked == [RELEASE_ID]


async def test_a_side_ending_asks_for_no_suggestion() -> None:
    """A side has no suggestion to make, and a session with no fact finder has
    no fact, so the ending is as it was."""
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(
        SideEnded(release_id=RELEASE_ID, side="A"), recommender=recommender
    )

    assert recommender.asked == []
    assert ending == SideEnded(release_id=RELEASE_ID, side="A")


async def test_a_side_ending_is_reported_with_a_fact_about_the_record() -> None:
    """A side that will be flipped is still worth one, unlike a suggestion,
    which only a finished record earns."""
    finder = ScriptedFactFinder(SIDE_FACT)

    ending = await ending_with(
        SideEnded(release_id=RELEASE_ID, side="A"), finder, ScriptedRecommender()
    )

    assert ending == SideEnded(release_id=RELEASE_ID, side="A", fact=SIDE_FACT)
    assert finder.asked == [(RELEASE_ID, "A")]


async def test_a_finished_record_is_worth_a_fact_too() -> None:
    ending = await ending_with(
        RecordEnded(release_id=RELEASE_ID, side="B"),
        ScriptedFactFinder(SIDE_FACT),
        ScriptedRecommender(PLAY_NEXT),
    )

    assert ending == RecordEnded(
        release_id=RELEASE_ID, side="B", fact=SIDE_FACT, play_next=PLAY_NEXT
    )


async def test_a_lift_asks_for_nothing() -> None:
    """A fact is for a listener holding the record, and a needle lifted
    mid-side left it on the platter."""
    finder = ScriptedFactFinder(SIDE_FACT)
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(Lifted(), finder, recommender)

    assert finder.asked == []
    assert recommender.asked == []
    assert ending == Lifted()


async def test_an_unidentified_record_is_asked_about_as_nothing() -> None:
    """A record nothing identified is one there is nothing to say about,
    which is the finder's to decide rather than a reason not to ask."""
    finder = ScriptedFactFinder()

    await ending_with(SideEnded(), finder)

    assert finder.asked == [(None, "")]


async def test_the_caller_is_not_held_up_while_the_ending_is_asked_about() -> None:
    """The fact is a read of the archive, and the record is off the platter
    while it is read: the dispatch returns and the ending goes out once the
    answer is in."""
    finder = SlowFactFinder(SIDE_FACT)
    events, sink = dispatching_through(finder)

    await events.dispatch(
        PlaybackEnded(occurred_at=AT, ending=SideEnded(release_id=RELEASE_ID, side="A"))
    )

    assert sink.sent == []
    finder.let.set()
    await events.drain()
    assert ended(sink) == SideEnded(release_id=RELEASE_ID, side="A", fact=SIDE_FACT)


async def test_what_follows_waits_for_the_ending_before_it() -> None:
    """The sinks hear the ending before the needle drop that follows it,
    however long the archive took to answer, and the caller waits for
    neither."""
    finder = SlowFactFinder(SIDE_FACT)
    events, sink = dispatching_through(finder)
    await events.dispatch(
        PlaybackEnded(occurred_at=AT, ending=SideEnded(release_id=RELEASE_ID, side="A"))
    )

    await events.dispatch(PlaybackStarted(occurred_at=AT))

    assert sink.sent == []
    finder.let.set()
    await events.drain()
    assert [kind for kind, _ in sink.sent] == ["playback_ended", "playback_started"]


async def test_closing_the_dispatcher_lets_the_ending_out_first() -> None:
    finder = SlowFactFinder(SIDE_FACT)
    events, sink = dispatching_through(finder)
    async with events:
        await events.dispatch(
            PlaybackEnded(
                occurred_at=AT, ending=SideEnded(release_id=RELEASE_ID, side="A")
            )
        )
        finder.let.set()

    assert ended(sink) == SideEnded(release_id=RELEASE_ID, side="A", fact=SIDE_FACT)


async def test_a_lookup_that_fails_costs_the_ending_its_fact_and_nothing_else() -> (
    None
):
    """The ending still goes out, bare, rather than the failure taking the
    events behind it down with it."""
    events, sink = dispatching_through(
        BrokenFactFinder(), ScriptedRecommender(PLAY_NEXT)
    )

    record_ended = RecordEnded(release_id=RELEASE_ID, side="B")
    await events.dispatch(PlaybackEnded(occurred_at=AT, ending=record_ended))
    await events.dispatch(PlaybackStarted(occurred_at=AT))
    await events.drain()

    assert ended(sink) == RecordEnded(
        release_id=RELEASE_ID, side="B", play_next=PLAY_NEXT
    )
    assert [kind for kind, _ in sink.sent] == ["playback_ended", "playback_started"]
