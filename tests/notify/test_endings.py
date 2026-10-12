import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.config import HistoryConfig
from now_spinning.history import History, HistoryReader
from now_spinning.notify.endings import EndingEnricher
from now_spinning.notify.fact_finder import CollectionFactFinder, FactFinder
from now_spinning.notify.history import HistorySink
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
from tests.facts.releases import release


async def test_a_finished_record_is_reported_with_what_to_play_next(
    tmp_path: Path,
) -> None:
    recommender = ScriptedRecommender(SUGGESTED_RELEASE)

    ending = await ending_with(
        tmp_path, RecordEnded(release=RELEASE, side="B"), recommender=recommender
    )

    assert ending == RecordEnded(
        release=RELEASE, side="B", suggestion=SUGGESTED_RELEASE
    )
    assert recommender.asked == [RELEASE.discogs_id]


async def test_a_side_ending_asks_for_no_suggestion(tmp_path: Path) -> None:
    recommender = ScriptedRecommender(SUGGESTED_RELEASE)

    ending = await ending_with(
        tmp_path, SideEnded(release=RELEASE, side="A"), recommender=recommender
    )

    assert recommender.asked == []
    assert ending == SideEnded(release=RELEASE, side="A")


async def test_a_side_ending_is_reported_with_a_fact_about_the_record(
    tmp_path: Path,
) -> None:
    fact_finder = ScriptedFactFinder(SIDE_FACT)

    ending = await ending_with(
        tmp_path,
        SideEnded(release=RELEASE, side="A"),
        fact_finder,
        ScriptedRecommender(),
    )

    assert ending == SideEnded(release=RELEASE, side="A", fact=SIDE_FACT)
    assert fact_finder.asked == [(RELEASE.discogs_id, "A")]


async def test_a_finished_record_is_worth_a_fact_too(tmp_path: Path) -> None:
    ending = await ending_with(
        tmp_path,
        RecordEnded(release=RELEASE, side="B"),
        ScriptedFactFinder(SIDE_FACT),
        ScriptedRecommender(SUGGESTED_RELEASE),
    )

    assert ending == RecordEnded(
        release=RELEASE, side="B", fact=SIDE_FACT, suggestion=SUGGESTED_RELEASE
    )


async def test_a_side_of_a_record_in_doubt_is_asked_about_nothing(
    tmp_path: Path,
) -> None:
    fact_finder = ScriptedFactFinder(SIDE_FACT)
    recommender = ScriptedRecommender(SUGGESTED_RELEASE)

    ending = await ending_with(
        tmp_path,
        SideEnded(release=RELEASE, side="A", settled=False),
        fact_finder,
        recommender,
    )

    assert fact_finder.asked == []
    assert ending == SideEnded(release=RELEASE, side="A", settled=False)


async def test_a_record_in_doubt_ends_with_neither_a_fact_nor_a_suggestion(
    tmp_path: Path,
) -> None:
    fact_finder = ScriptedFactFinder(SIDE_FACT)
    recommender = ScriptedRecommender(SUGGESTED_RELEASE)

    ending = await ending_with(
        tmp_path,
        RecordEnded(release=RELEASE, side="B", settled=False),
        fact_finder,
        recommender,
    )

    assert fact_finder.asked == []
    assert recommender.asked == []
    assert ending == RecordEnded(release=RELEASE, side="B", settled=False)


async def test_a_lift_asks_for_nothing(tmp_path: Path) -> None:
    fact_finder = ScriptedFactFinder(SIDE_FACT)
    recommender = ScriptedRecommender(SUGGESTED_RELEASE)

    ending = await ending_with(tmp_path, Lifted(), fact_finder, recommender)

    assert fact_finder.asked == []
    assert recommender.asked == []
    assert ending == Lifted()


async def ending_with(
    history_dir: Path,
    ending: Ending,
    fact_finder: FactFinder | None = None,
    recommender: Recommender | None = None,
) -> Ending:
    event_dispatcher, sink = dispatching_through(history_dir, fact_finder, recommender)
    await event_dispatcher.dispatch(fakes.ended_playback(AT, ending))
    await event_dispatcher.drain()
    return ended(sink)


class ScriptedFactFinder(FactFinder):
    def __init__(self, answer: Fact | None = None) -> None:
        self.answer = answer
        self.asked: list[tuple[int, str]] = []
        self.sides_started_at: list[datetime] = []

    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        self.asked.append((release_id, side))
        self.sides_started_at.append(side_started_at)
        return self.answer


async def test_the_fact_finder_is_told_when_the_side_went_on(tmp_path: Path) -> None:
    fact_finder = ScriptedFactFinder(SIDE_FACT)
    event_dispatcher, _ = dispatching_through(tmp_path, fact_finder)
    side_started_at = AT - timedelta(minutes=20)

    await event_dispatcher.dispatch(
        PlaybackEnded(
            occurred_at=AT,
            ending=SideEnded(release=RELEASE, side="A"),
            started_at=side_started_at,
        )
    )
    await event_dispatcher.drain()

    assert fact_finder.sides_started_at == [side_started_at]


async def test_the_caller_is_not_held_up_while_the_ending_is_asked_about(
    tmp_path: Path,
) -> None:
    fact_finder = SlowFactFinder(SIDE_FACT)
    event_dispatcher, sink = dispatching_through(tmp_path, fact_finder)

    await event_dispatcher.dispatch(
        fakes.ended_playback(AT, SideEnded(release=RELEASE, side="A"))
    )

    assert sink.sent == []
    fact_finder.let.set()
    await event_dispatcher.drain()
    assert ended(sink) == SideEnded(release=RELEASE, side="A", fact=SIDE_FACT)


async def test_what_follows_waits_for_the_ending_before_it(tmp_path: Path) -> None:
    fact_finder = SlowFactFinder(SIDE_FACT)
    event_dispatcher, sink = dispatching_through(tmp_path, fact_finder)
    await event_dispatcher.dispatch(
        fakes.ended_playback(AT, SideEnded(release=RELEASE, side="A"))
    )

    await event_dispatcher.dispatch(PlaybackStarted(occurred_at=AT))

    assert sink.sent == []
    fact_finder.let.set()
    await event_dispatcher.drain()
    assert [kind for kind, _ in sink.sent] == ["playback_ended", "playback_started"]


async def test_closing_the_dispatcher_lets_the_ending_out_first(tmp_path: Path) -> None:
    fact_finder = SlowFactFinder(SIDE_FACT)
    event_dispatcher, sink = dispatching_through(tmp_path, fact_finder)
    async with event_dispatcher:
        await event_dispatcher.dispatch(
            fakes.ended_playback(AT, SideEnded(release=RELEASE, side="A"))
        )
        fact_finder.let.set()

    assert ended(sink) == SideEnded(release=RELEASE, side="A", fact=SIDE_FACT)


AT = datetime(2026, 1, 1, tzinfo=UTC)

SUGGESTED_RELEASE = SuggestedRelease(
    release=ReleaseInfo(
        discogs_id=2, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
    ),
    shared=("Jazz",),
)

SIDE_FACT = Fact(
    text="Side B holds the longest track on the album, at 17:29",
    shape="long_track_ahead",
    group="ahead",
)


class SlowFactFinder(FactFinder):
    def __init__(self, answer: Fact) -> None:
        self.answer = answer
        self.let = asyncio.Event()

    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        await self.let.wait()
        return self.answer


async def test_a_lookup_that_fails_costs_the_ending_its_fact_and_nothing_else(
    tmp_path: Path,
) -> None:
    event_dispatcher, sink = dispatching_through(
        tmp_path, BrokenFactFinder(), ScriptedRecommender(SUGGESTED_RELEASE)
    )

    record_ended = RecordEnded(release=RELEASE, side="B")
    await event_dispatcher.dispatch(fakes.ended_playback(AT, record_ended))
    await event_dispatcher.dispatch(PlaybackStarted(occurred_at=AT))
    await event_dispatcher.drain()

    assert ended(sink) == RecordEnded(
        release=RELEASE, side="B", suggestion=SUGGESTED_RELEASE
    )
    assert [kind for kind, _ in sink.sent] == ["playback_ended", "playback_started"]


async def test_an_ending_out_of_time_leaves_no_fact_in_the_history(
    tmp_path: Path,
) -> None:
    fact_finder = CollectionFactFinder(InMemoryCollection([LONG_SIDE_B, ELLINGTON]))
    history_dir = tmp_path / "history"
    sink = fakes.FakeSink()
    event_dispatcher = EventDispatcher(
        [HistorySink(HistoryConfig(enabled=True, dir=history_dir)), sink],
        enricher=EndingEnricher(
            HistoryReader(history_dir),
            fact_finder=fact_finder,
            recommender=HangingRecommender(),
        ),
        enrich_deadline_s=0.5,
    )
    record_ended = RecordEnded(release=LONG_SIDE_B.info(), side="A")

    async with event_dispatcher:
        await event_dispatcher.dispatch(fakes.ended_playback(AT, record_ended))

    assert ended(sink) == record_ended
    assert list(history_dir.glob("*.jsonl")) == []


LONG_SIDE_B = release(1, tracks=[("A1", "Opener", 300), ("B1", "Sister Ray", 1049)])
ELLINGTON = release(2, artist="Ellington", tracks=[("A1", "Caravan Nights", 320)])


class HangingRecommender(Recommender):
    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        await asyncio.Event().wait()
        return None


class ScriptedRecommender(Recommender):
    def __init__(self, answer: SuggestedRelease | None = None) -> None:
        self.answer = answer
        self.asked: list[int] = []

    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        self.asked.append(after_release_id)
        return self.answer


def dispatching_through(
    history_dir: Path,
    fact_finder: FactFinder | None = None,
    recommender: Recommender | None = None,
) -> tuple[EventDispatcher, fakes.FakeSink]:
    sink = fakes.FakeSink()
    enricher = EndingEnricher(
        HistoryReader(history_dir), fact_finder=fact_finder, recommender=recommender
    )
    return EventDispatcher([sink], enricher=enricher), sink


def ended(sink: fakes.FakeSink) -> Ending:
    return fakes.playback_ended_of(sink).ending


class BrokenFactFinder(FactFinder):
    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        raise RuntimeError("the archive is unreadable")


async def test_a_record_ending_reads_the_history_once_for_both_lookups(
    tmp_path: Path,
) -> None:
    fact_finder = HistoryNotingFactFinder()
    recommender = HistoryNotingRecommender()
    sink = fakes.FakeSink()
    event_dispatcher = EventDispatcher(
        [sink],
        enricher=EndingEnricher(
            HistoryReader(tmp_path), fact_finder=fact_finder, recommender=recommender
        ),
    )

    await event_dispatcher.dispatch(
        fakes.ended_playback(AT, RecordEnded(release=RELEASE, side="B"))
    )
    await event_dispatcher.drain()

    (fact_history,) = fact_finder.histories
    (suggestion_history,) = recommender.histories
    assert fact_history is suggestion_history


RELEASE = ReleaseInfo(discogs_id=1, artist="Artist", title="Record", cover_image=None)


class HistoryNotingFactFinder(FactFinder):
    def __init__(self) -> None:
        self.histories: list[History] = []

    async def find(
        self,
        release_id: int,
        side: str,
        at: datetime,
        *,
        history: History,
        side_started_at: datetime,
    ) -> Fact | None:
        self.histories.append(history)
        return None


class HistoryNotingRecommender(Recommender):
    def __init__(self) -> None:
        self.histories: list[History] = []

    async def suggest(
        self, after_release_id: int, at: datetime, *, history: History
    ) -> SuggestedRelease | None:
        self.histories.append(history)
        return None


async def test_an_ending_whose_history_cannot_be_read_goes_out_as_it_was(
    tmp_path: Path,
) -> None:
    (tmp_path / "2026-08.jsonl").mkdir()
    fact_finder = HistoryNotingFactFinder()
    recommender = HistoryNotingRecommender()
    sink = fakes.FakeSink()
    event_dispatcher = EventDispatcher(
        [sink],
        enricher=EndingEnricher(
            HistoryReader(tmp_path), fact_finder=fact_finder, recommender=recommender
        ),
    )
    record_ended = RecordEnded(release=RELEASE, side="B")

    await event_dispatcher.dispatch(fakes.ended_playback(AT, record_ended))
    await event_dispatcher.drain()

    assert fact_finder.histories == []
    assert recommender.histories == []
    assert ended(sink) == record_ended
