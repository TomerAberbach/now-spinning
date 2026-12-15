import asyncio
import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from now_spinning import journal
from now_spinning.collection.collection import Collection, InMemoryCollection
from now_spinning.collection.release import Release, Track
from now_spinning.config import HistoryConfig
from now_spinning.files import stamp
from now_spinning.journal.reader import of_kind
from now_spinning.notify.history import (
    AppendListen,
    AppendPlayback,
    HistorySink,
    HistoryTally,
    Replace,
)
from now_spinning.playback import (
    Fact,
    IdentifiedAs,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    SuggestedRelease,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
    TrackStarted,
)
from tests import fakes


async def test_a_played_track_is_written_when_it_ends(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=200, identified=[(5, snapshot(), False)])

    (listen,) = listens(tmp_path)
    assert listen["release"] == {
        "discogs_id": 12345,
        "artist": "Talk Talk",
        "title": "Spirit of Eden",
    }
    assert listen["track"] == {
        "side": "A",
        "position": "A2",
        "index": 1,
        "title": "Eden",
        "duration_ms": 380_000,
    }
    assert listen["ended_at"] == "2026-08-08T20:17:20Z"
    assert listen["anchored_by"] == "fingerprint"
    assert listen["title_similarity"] == 94.0
    assert listen["corrected"] is False


async def test_a_track_nothing_identified_is_still_recorded(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=120)

    (listen,) = listens(tmp_path)
    assert listen["release"] is None
    assert listen["track"] is None
    assert listen["anchored_by"] is None


async def test_a_track_not_in_the_collection_is_recorded_as_it_was_identified(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(TrackStarted(occurred_at=moment(0)))
        await sink.handle(
            TrackEnded(
                occurred_at=moment(180),
                identified_as=IdentifiedAs("Anarbor", "You And I", 178_000),
            )
        )

    (listen,) = listens(tmp_path)
    assert listen["release"] is None
    assert listen["identified_as"] == {
        "artist": "Anarbor",
        "title": "You And I",
        "duration_ms": 178_000,
    }


async def test_a_side_is_named_once_the_collection_gains_its_record(
    tmp_path: Path, journal_file: Path
) -> None:
    collection = _GrowingCollection()
    async with running(tmp_path, collection) as sink:
        await play_bought_later_side(sink)
        await _until_written(tmp_path, kind="playback")

        collection.gain(BOUGHT_LATER)
        await _until_named(tmp_path)

    (listen, playback) = lines(tmp_path)
    assert listen["track"]["position"] == "B1"
    assert listen["corrected"] is True
    assert playback["release"]["discogs_id"] == BOUGHT_LATER.discogs_id
    assert playback["side"] == "B"
    journal.close()
    [named] = of_kind(journal_file, "history.side_named")
    assert named["release_id"] == BOUGHT_LATER.discogs_id


async def test_a_side_is_named_at_the_start_after_its_record_was_gained(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play_bought_later_side(sink)

    async with running(tmp_path, InMemoryCollection([BOUGHT_LATER])):
        await _until_named(tmp_path)

    (listen, _) = lines(tmp_path)
    assert listen["track"]["position"] == "B1"


async def test_a_side_whose_record_was_gained_while_it_played_is_named_when_it_ends(
    tmp_path: Path,
) -> None:
    collection = _GrowingCollection()
    async with running(tmp_path, collection) as sink:
        collection.gain(BOUGHT_LATER)
        await asyncio.sleep(0)

        await play_bought_later_side(sink)
        await _until_written(tmp_path, kind="playback")
        await _until_named(tmp_path)

    (listen, _) = lines(tmp_path)
    assert listen["track"]["position"] == "B1"


BOUGHT_LATER = Release(
    discogs_id=9,
    artist="Anarbor",
    title="Free Your Mind",
    tracks=(Track("A1", "Halfway Sober"), Track("B1", "You And I")),
)


class _GrowingCollection(InMemoryCollection):
    def __init__(self) -> None:
        super().__init__([])
        self._gained: list[Release] = []
        self._moved = asyncio.Event()

    @property
    def releases(self) -> Sequence[Release]:
        return self._gained

    @property
    def generation(self) -> int:
        return len(self._gained)

    async def wait_past(self, generation: int) -> int:
        while self.generation == generation:
            self._moved.clear()
            await self._moved.wait()
        return self.generation

    def gain(self, release: Release) -> None:
        self._gained.append(release)
        self._moved.set()


async def play_bought_later_side(sink: HistorySink) -> None:
    await sink.handle(PlaybackStarted(occurred_at=moment(0)))
    await sink.handle(TrackStarted(occurred_at=moment(1)))
    await sink.handle(
        TrackEnded(
            occurred_at=moment(180),
            identified_as=IdentifiedAs("Anarbor", "You And I", 178_000),
        )
    )
    await sink.handle(PlaybackEnded(occurred_at=moment(190), started_at=moment(0)))


async def _until_written(tmp_path: Path, *, kind: str) -> None:
    async with asyncio.timeout(2.0):
        while not any(line["kind"] == kind for line in lines(tmp_path)):
            await asyncio.sleep(0.01)


async def _until_named(tmp_path: Path) -> None:
    async with asyncio.timeout(2.0):
        while any(line["release"] is None for line in lines(tmp_path)):
            await asyncio.sleep(0.01)


async def test_a_track_advanced_onto_from_the_tracklist_says_so(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink,
            started=0,
            ended=100,
            identified=[(0, snapshot(fingerprint=None), False)],
        )

    assert listens(tmp_path)[0]["anchored_by"] == "tracklist"


async def test_the_side_ending_is_carried_onto_its_last_track(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=100, side_ended=True)

    assert listens(tmp_path)[0]["ended_side"] is True


async def test_a_fingerprint_anchors_the_start_before_the_answer_arrived(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink,
            started=0,
            ended=200,
            identified=[(20, snapshot(play_offset_ms=18_000), False)],
        )

    assert listens(tmp_path)[0]["started_at"] == "2026-08-08T20:14:02Z"


async def test_the_tracklist_does_not_move_a_start_a_fingerprint_measured(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink,
            started=0,
            ended=200,
            identified=[
                (20, snapshot(play_offset_ms=18_000), False),
                (60, snapshot(fingerprint=None, play_offset_ms=50_000), False),
            ],
        )

    assert listens(tmp_path)[0]["started_at"] == "2026-08-08T20:14:02Z"


async def test_a_correction_onto_the_next_track_becomes_two_listens(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink,
            started=0,
            ended=400,
            identified=[
                (5, snapshot(track_index=1, position="A2", title="Eden"), False),
                (
                    200,
                    snapshot(
                        track_index=2,
                        position="A3",
                        title="Desire",
                        play_offset_ms=30_000,
                    ),
                    True,
                ),
            ],
        )

    first, second = listens(tmp_path)
    assert first["track"]["title"] == "Eden"
    assert first["ended_at"] == second["started_at"] == "2026-08-08T20:16:50Z"
    assert second["track"]["title"] == "Desire"
    assert second["corrected"] is True
    assert first["corrected"] is False


async def test_an_identification_landing_after_the_track_ended_corrects_it(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=200)

        await sink.handle(
            TrackIdentified(
                occurred_at=moment(210),
                now_playing=snapshot(play_offset_ms=100_000),
                corrects=True,
            )
        )

    (listen,) = listens(tmp_path)
    assert listen["track"]["title"] == "Eden"
    assert listen["corrected"] is True
    assert listen["ended_at"] == "2026-08-08T20:17:20Z"


async def test_a_correction_reaching_past_the_track_it_names_is_left_alone(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=100)

        await sink.handle(
            TrackIdentified(
                occurred_at=moment(300), now_playing=snapshot(), corrects=True
            )
        )

    assert listens(tmp_path)[0]["release"] is None


async def test_a_late_identification_names_the_unidentified_tracks_before_it(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(sink, started=0, ended=379)
        await play(sink, started=389, ended=822)
        await play(
            sink,
            started=827,
            ended=1_190,
            identified=[(887, THIRD_TRACK, False)],
            earlier_on_side=EARLIER,
        )

    assert [listen["track"]["position"] for listen in listens(tmp_path)] == [
        "A1",
        "A2",
        "A3",
    ]
    assert [listen["anchored_by"] for listen in listens(tmp_path)] == [
        "tracklist",
        "tracklist",
        "fingerprint",
    ]
    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["listens"] == 3


@pytest.mark.parametrize(
    "unidentified",
    [
        pytest.param([(0, 379), (389, 600), (610, 822)], id="a rest split a track"),
        pytest.param([(0, 822)], id="a track change went unseen"),
        pytest.param([(0, 300), (310, 822)], id="a track of another duration"),
    ],
)
async def test_unidentified_tracks_that_fit_no_tracklist_stay_unnamed(
    unidentified: list[tuple[float, float]], tmp_path: Path
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        for started, ended in unidentified:
            await play(sink, started=started, ended=ended)
        await play(
            sink,
            started=827,
            ended=1_190,
            identified=[(887, THIRD_TRACK, False)],
            earlier_on_side=EARLIER,
        )

    *earlier, last = listens(tmp_path)
    assert [listen["track"] for listen in earlier] == [None] * len(unidentified)
    assert last["track"]["position"] == "A3"


async def test_tracks_named_late_lose_their_names_to_another_record(
    tmp_path: Path,
) -> None:
    other_record = replace(
        THIRD_TRACK,
        release=replace(THIRD_TRACK.release, discogs_id=999),
        play_offset_ms=80_000,
    )
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(sink, started=0, ended=379)
        await play(sink, started=389, ended=822)
        await sink.handle(TrackStarted(occurred_at=moment(827)))
        await sink.handle(
            TrackIdentified(
                occurred_at=moment(887),
                now_playing=THIRD_TRACK,
                earlier_on_side=EARLIER,
            )
        )
        await sink.handle(
            TrackIdentified(
                occurred_at=moment(907), now_playing=other_record, corrects=True
            )
        )

    earlier = listens(tmp_path)[:2]
    assert [listen["release"] for listen in earlier] == [None, None]


async def test_a_side_is_recorded_with_the_tracks_it_held(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(sink, started=5, ended=200, identified=[(10, snapshot(), False)])
        await play(
            sink,
            started=210,
            ended=400,
            identified=[(215, snapshot(track_index=2, position="A3"), False)],
            side_ended=True,
        )
        await sink.handle(
            fakes.ended_playback(
                moment(410), SideEnded(release=snapshot().release, side="A")
            )
        )

    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["listens"] == 2
    assert playback["side"] == "A"
    assert playback["release"]["title"] == "Spirit of Eden"
    assert playback["ended_side"] is True


async def test_the_fact_and_suggestion_an_ending_went_out_with_follow_its_side(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(sink, started=5, ended=200, identified=[(10, snapshot(), False)])
        await sink.handle(
            fakes.ended_playback(
                moment(210),
                RecordEnded(
                    release=snapshot().release,
                    side="A",
                    fact=Fact(text="a sentence", shape="s", group="g"),
                    suggestion=SuggestedRelease(release=SUGGESTED, shared=()),
                ),
            )
        )

    written = lines(tmp_path)
    assert [line["kind"] for line in written] == [
        "listen",
        "playback",
        "fact",
        "suggestion",
    ]
    fact_line, suggestion_line = written[2:]
    assert fact_line["release"]["discogs_id"] == 12345
    assert fact_line["fact"] == {"text": "a sentence", "shape": "s", "group": "g"}
    assert suggestion_line["release"]["discogs_id"] == SUGGESTED.discogs_id
    assert suggestion_line["after"]["discogs_id"] == 12345
    assert (
        fact_line["started_at"] == suggestion_line["started_at"] == stamp(moment(210))
    )


async def test_the_fact_and_suggestion_lines_are_journaled(
    tmp_path: Path, journal_file: Path
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await sink.handle(
            fakes.ended_playback(
                moment(210),
                SideEnded(
                    release=snapshot().release,
                    side="A",
                    fact=Fact(text="a sentence", shape="s", group="g"),
                    suggestion=SuggestedRelease(release=SUGGESTED, shared=()),
                ),
            )
        )

    journal.close()
    (fact_entry,) = of_kind(journal_file, "history.fact_recorded")
    (suggestion_entry,) = of_kind(journal_file, "history.suggestion_recorded")
    assert fact_entry["shape"] == "s"
    assert suggestion_entry["release_id"] == SUGGESTED.discogs_id


SUGGESTED = ReleaseInfo(
    discogs_id=2, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
)


async def test_the_suggestion_a_side_ending_went_out_with_follows_its_side(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await sink.handle(
            fakes.ended_playback(
                moment(210),
                SideEnded(
                    release=snapshot().release,
                    side="A",
                    suggestion=SuggestedRelease(release=SUGGESTED, shared=()),
                ),
            )
        )

    assert [line["kind"] for line in lines(tmp_path)] == ["playback", "suggestion"]


async def test_an_ending_with_neither_fact_nor_suggestion_writes_only_its_side(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await sink.handle(
            fakes.ended_playback(
                moment(210), RecordEnded(release=snapshot().release, side="A")
            )
        )

    assert [line["kind"] for line in lines(tmp_path)] == ["playback"]


async def test_a_side_nothing_identified_is_still_recorded(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(sink, started=5, ended=100)
        await sink.handle(fakes.ended_playback(moment(110)))

    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["release"] is None
    assert playback["listens"] == 1


async def test_lines_go_to_the_month_the_track_started_in(tmp_path: Path) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=100)

    assert [path.name for path in (tmp_path / "history").iterdir()] == ["2026-08.jsonl"]


async def test_a_shutdown_ends_the_side_still_playing_at_the_shutdown_instant(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await sink.handle(TrackStarted(occurred_at=moment(2)))
        await sink.handle(
            TrackIdentified(
                occurred_at=moment(5), now_playing=snapshot(), corrects=False
            )
        )

    (listen,) = listens(tmp_path)
    assert listen["ended_at"] == "2026-08-08T20:34:00Z"
    assert listen["ended_side"] is False
    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["listens"] == 1
    assert playback["ended_at"] == "2026-08-08T20:34:00Z"


async def test_a_correction_reaching_before_the_open_track_replaces_it(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(sink, started=0, ended=200, identified=[(5, snapshot(), False)])
        await play(
            sink,
            started=205,
            ended=400,
            identified=[
                (210, snapshot(track_index=2, position="A3", title="Desire"), False),
                (
                    260,
                    snapshot(
                        track_index=3,
                        position="A4",
                        title="Inheritance",
                        play_offset_ms=70_000,
                    ),
                    True,
                ),
            ],
        )

    first, second = listens(tmp_path)
    assert first["track"]["title"] == "Eden"
    assert second["track"]["title"] == "Inheritance"
    assert second["corrected"] is True
    assert second["started_at"] <= second["ended_at"]
    assert second["started_at"] >= first["ended_at"]


def test_nothing_settles_until_a_track_ends() -> None:
    tally = HistoryTally()

    writes = tally.apply(PlaybackStarted(occurred_at=moment(0)))
    writes += tally.apply(TrackStarted(occurred_at=moment(2)))
    writes += tally.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    assert writes == []


def test_a_track_ending_settles_one_listen_from_where_it_started() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(
        TrackIdentified(
            occurred_at=moment(5),
            now_playing=snapshot(play_offset_ms=5_000),
            corrects=False,
        )
    )

    (write,) = tally.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    assert isinstance(write, AppendListen)
    assert write.listen.started_at == moment(0)
    assert write.listen.identity is not None
    assert write.listen.identity.track.title == "Eden"
    assert write.listen.seconds == 200


def test_an_unidentified_track_starts_where_its_faint_intro_did() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(60), music_played_s=4.5))

    (write,) = tally.apply(TrackEnded(occurred_at=moment(200)))

    assert isinstance(write, AppendListen)
    assert write.listen.started_at == moment(55.5)


def test_an_unidentified_track_never_starts_before_the_track_before_it_ended() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(TrackEnded(occurred_at=moment(58)))
    tally.apply(TrackStarted(occurred_at=moment(60), music_played_s=4.5))

    (write,) = tally.apply(TrackEnded(occurred_at=moment(200)))

    assert isinstance(write, AppendListen)
    assert write.listen.started_at == moment(58)


def test_a_re_drop_mid_track_counts_from_the_needle_drop() -> None:
    tally = HistoryTally()
    tally.apply(PlaybackStarted(occurred_at=moment(0)))
    tally.apply(TrackStarted(occurred_at=moment(2)))
    tally.apply(
        TrackIdentified(
            occurred_at=moment(14),
            now_playing=snapshot(play_offset_ms=90_000),
            corrects=False,
        )
    )

    (write,) = tally.apply(TrackEnded(occurred_at=moment(60), side_ended=False))

    assert isinstance(write, AppendListen)
    assert write.listen.started_at == moment(0)


def test_a_late_identification_settles_as_a_replacement_of_what_was_written() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    (appended,) = tally.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    (write,) = tally.apply(
        TrackIdentified(
            occurred_at=moment(210),
            now_playing=snapshot(play_offset_ms=100_000),
            corrects=True,
        )
    )

    assert isinstance(appended, AppendListen)
    assert isinstance(write, Replace)
    assert write.listen.started_at == appended.listen.started_at
    assert write.listen.ended_at == appended.listen.ended_at
    assert write.listen.identity is not None
    assert write.listen.identity.track.title == "Eden"
    assert write.listen.corrected is True


def test_closing_settles_the_track_and_the_side_still_playing() -> None:
    tally = HistoryTally()
    tally.apply(PlaybackStarted(occurred_at=moment(0)))
    tally.apply(TrackStarted(occurred_at=moment(2)))
    tally.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    listen, playback = tally.close(moment(1_200))

    assert isinstance(listen, AppendListen) and isinstance(playback, AppendPlayback)
    assert listen.listen.ended_at == playback.playback.ended_at == moment(1_200)
    assert playback.playback.listens == 1
    assert tally.close(moment(1_300)) == []


def test_a_shutdown_clock_behind_the_last_event_ends_nothing_before_it() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    (listen,) = tally.close(moment(-60))

    assert isinstance(listen, AppendListen)
    assert listen.listen.ended_at == moment(5)


def test_a_correction_anchored_before_the_open_track_writes_no_negative_listen() -> (
    None
):
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    writes = tally.apply(
        TrackIdentified(
            occurred_at=moment(60),
            now_playing=snapshot(
                track_index=2, position="A3", title="Desire", play_offset_ms=90_000
            ),
            corrects=True,
        )
    )
    (ended,) = tally.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    assert writes == []
    assert isinstance(ended, AppendListen)
    assert ended.listen.identity is not None
    assert ended.listen.identity.track.title == "Desire"
    assert ended.listen.corrected is True
    assert ended.listen.seconds > 0


async def test_a_track_two_pressings_could_be_is_written_without_a_release(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await sink.handle(PlaybackStarted(occurred_at=moment(0)))
        await play(
            sink, started=0, ended=200, identified=[(5, snapshot(settled=False), False)]
        )
        await sink.handle(fakes.ended_playback(moment(210)))

    (listen,) = listens(tmp_path)
    assert listen["release"] is None
    assert listen["track"] is None
    assert listen["anchored_by"] is None
    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["release"] is None


async def test_a_track_that_settles_while_playing_is_written_as_what_settled(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink,
            started=0,
            ended=200,
            identified=[
                (5, snapshot(settled=False, play_offset_ms=5_000), False),
                (60, snapshot(play_offset_ms=60_000), True),
            ],
        )

    (listen,) = listens(tmp_path)
    assert listen["release"]["discogs_id"] == 12345
    assert listen["track"]["title"] == "Eden"
    assert listen["started_at"] == "2026-08-08T20:14:00Z"
    assert listen["corrected"] is True


async def test_a_track_that_settles_after_it_ended_is_corrected(
    tmp_path: Path,
) -> None:
    async with running(tmp_path) as sink:
        await play(
            sink, started=0, ended=200, identified=[(5, snapshot(settled=False), False)]
        )

        await sink.handle(
            TrackIdentified(
                occurred_at=moment(210),
                now_playing=snapshot(play_offset_ms=100_000),
                corrects=True,
            )
        )

    (listen,) = listens(tmp_path)
    assert listen["release"]["discogs_id"] == 12345
    assert listen["corrected"] is True


@asynccontextmanager
async def running(
    tmp_path: Path, collection: Collection | None = None
) -> AsyncGenerator[HistorySink]:
    """A sink whose writes are on disk once the ``async with`` exits."""
    sink = HistorySink(
        HistoryConfig(enabled=True, dir=tmp_path / "history"),
        collection or InMemoryCollection([]),
        min_title_similarity=0.8,
        wall_clock=lambda: STOPPED_AT,
    )
    await sink.start()
    yield sink
    await sink.stop()


def moment(seconds: float) -> datetime:
    return AT + timedelta(seconds=seconds)


AT = datetime(2026, 8, 8, 20, 14, 0, tzinfo=UTC)
STOPPED_AT = moment(1_200)


async def play(
    sink: HistorySink,
    *,
    started: float,
    ended: float,
    identified: Sequence[tuple[float, NowPlayingSnapshot, bool]] = (),
    side_ended: bool = False,
    earlier_on_side: tuple[TrackInfo, ...] = (),
) -> None:
    await sink.handle(TrackStarted(occurred_at=moment(started)))
    for at, now_playing, corrects in identified:
        await sink.handle(
            TrackIdentified(
                occurred_at=moment(at),
                now_playing=now_playing,
                corrects=corrects,
                earlier_on_side=earlier_on_side,
            )
        )
    await sink.handle(TrackEnded(occurred_at=moment(ended), side_ended=side_ended))


def listens(tmp_path: Path) -> list[dict[str, Any]]:
    return [line for line in lines(tmp_path) if line["kind"] == "listen"]


def lines(tmp_path: Path) -> list[dict[str, Any]]:
    appended = sorted((tmp_path / "history").glob("*.jsonl"))
    return [
        json.loads(line)
        for path in appended
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def test_an_unsettled_identification_names_no_record_on_a_written_track() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    writes = tally.apply(
        TrackIdentified(
            occurred_at=moment(210),
            now_playing=snapshot(settled=False, play_offset_ms=100_000),
            corrects=True,
        )
    )

    assert writes == []


def test_a_record_falling_into_doubt_ends_what_was_settled_at_the_boundary() -> None:
    tally = HistoryTally()
    tally.apply(TrackStarted(occurred_at=moment(0)))
    tally.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    (ended,) = tally.apply(
        TrackIdentified(
            occurred_at=moment(120),
            now_playing=snapshot(
                settled=False, track_index=2, position="A3", play_offset_ms=20_000
            ),
            corrects=True,
        )
    )
    (open_listen,) = tally.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    assert isinstance(ended, AppendListen) and isinstance(open_listen, AppendListen)
    assert ended.listen.identity is not None
    assert ended.listen.ended_at == moment(100)
    assert open_listen.listen.identity is None
    assert open_listen.listen.started_at == moment(100)


def snapshot(
    *,
    track_index: int = 1,
    position: str = "A2",
    title: str = "Eden",
    play_offset_ms: int = 0,
    fingerprint: str | None = "acr-1",
    duration_ms: int | None = 380_000,
    settled: bool = True,
) -> NowPlayingSnapshot:
    return NowPlayingSnapshot(
        release=ReleaseInfo(
            discogs_id=12345,
            artist="Talk Talk",
            title="Spirit of Eden",
            cover_image=None,
        ),
        track=TrackInfo(
            side="A",
            position=position,
            index=track_index,
            title=title,
            duration_ms=duration_ms,
        ),
        play_offset_ms=play_offset_ms,
        fingerprint_id=fingerprint,
        title_similarity=94.0,
        next_track=None,
        settled=settled,
    )


THIRD_TRACK = snapshot(track_index=3, position="A3", play_offset_ms=60_000)
EARLIER = (
    TrackInfo(side="A", position="A1", index=1, title="One", duration_ms=380_000),
    TrackInfo(side="A", position="A2", index=2, title="Two", duration_ms=431_000),
)
