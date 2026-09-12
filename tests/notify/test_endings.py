import asyncio
from datetime import UTC, datetime

from now_spinning.notify.endings import EndingEnricher
from now_spinning.notify.fact_finder import FactFinder
from now_spinning.notify.recommender import Recommender
from now_spinning.notify.sinks import EventDispatcher
from now_spinning.playback import (
    Ending,
    Fact,
    Lifted,
    PlaybackEnded,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    SuggestedRelease,
)
from tests import fakes

AT = datetime(2026, 1, 1, tzinfo=UTC)
RELEASE_ID = 1


class ScriptedRecommender(Recommender):
    def __init__(self, answer: SuggestedRelease | None = None) -> None:
        self.answer = answer
        self.asked: list[int] = []

    async def suggest(self, after: int, at: datetime) -> SuggestedRelease | None:
        self.asked.append(after)
        return self.answer


PLAY_NEXT = SuggestedRelease(
    release=ReleaseInfo(
        discogs_id=2, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
    ),
    shared=("Jazz",),
)


class ScriptedFactFinder(FactFinder):
    def __init__(self, answer: Fact | None = None) -> None:
        self.answer = answer
        self.asked: list[tuple[int, str]] = []

    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        self.asked.append((release_id, side))
        return self.answer


class SlowFactFinder(FactFinder):
    def __init__(self, answer: Fact) -> None:
        self.answer = answer
        self.let = asyncio.Event()

    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
        await self.let.wait()
        return self.answer


class BrokenFactFinder(FactFinder):
    async def find(self, release_id: int, side: str, at: datetime) -> Fact | None:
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
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(
        RecordEnded(release_id=RELEASE_ID, side="B"), recommender=recommender
    )

    assert ending == RecordEnded(release_id=RELEASE_ID, side="B", suggestion=PLAY_NEXT)
    assert recommender.asked == [RELEASE_ID]


async def test_a_side_ending_asks_for_no_suggestion() -> None:
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(
        SideEnded(release_id=RELEASE_ID, side="A"), recommender=recommender
    )

    assert recommender.asked == []
    assert ending == SideEnded(release_id=RELEASE_ID, side="A")


async def test_a_side_ending_is_reported_with_a_fact_about_the_record() -> None:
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
        release_id=RELEASE_ID, side="B", fact=SIDE_FACT, suggestion=PLAY_NEXT
    )


async def test_a_lift_asks_for_nothing() -> None:
    finder = ScriptedFactFinder(SIDE_FACT)
    recommender = ScriptedRecommender(PLAY_NEXT)

    ending = await ending_with(Lifted(), finder, recommender)

    assert finder.asked == []
    assert recommender.asked == []
    assert ending == Lifted()


async def test_the_caller_is_not_held_up_while_the_ending_is_asked_about() -> None:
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


async def test_a_lookup_that_fails_costs_the_ending_its_fact_and_nothing_else() -> None:
    events, sink = dispatching_through(
        BrokenFactFinder(), ScriptedRecommender(PLAY_NEXT)
    )

    record_ended = RecordEnded(release_id=RELEASE_ID, side="B")
    await events.dispatch(PlaybackEnded(occurred_at=AT, ending=record_ended))
    await events.dispatch(PlaybackStarted(occurred_at=AT))
    await events.drain()

    assert ended(sink) == RecordEnded(
        release_id=RELEASE_ID, side="B", suggestion=PLAY_NEXT
    )
    assert [kind for kind, _ in sink.sent] == ["playback_ended", "playback_started"]
