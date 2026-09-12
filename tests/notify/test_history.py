"""The listening history: what a played track leaves on disk, and what the
events come to before anything is written."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from now_spinning.config import HistoryConfig
from now_spinning.notify.history import (
    AppendListen,
    AppendPlayback,
    HistorySink,
    Ledger,
    Replace,
)
from now_spinning.playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackStarted,
    ReleaseInfo,
    SideEnded,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
    TrackStarted,
)

AT = datetime(2026, 8, 8, 20, 14, 0, tzinfo=UTC)


def moment(seconds: float) -> datetime:
    return AT + timedelta(seconds=seconds)


def snapshot(
    *,
    track_index: int = 1,
    position: str = "A2",
    title: str = "Eden",
    play_offset_ms: int = 0,
    fingerprint: str | None = "acr-1",
    duration_ms: int | None = 380_000,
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
        match_similarity=94.0,
        next_track=None,
    )


def a_sink(tmp_path: Path) -> HistorySink:
    return HistorySink(HistoryConfig(enabled=True, dir=tmp_path / "history"))


def lines(tmp_path: Path) -> list[dict[str, Any]]:
    written = sorted((tmp_path / "history").glob("*.jsonl"))
    return [
        json.loads(line)
        for path in written
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def listens(tmp_path: Path) -> list[dict[str, Any]]:
    return [line for line in lines(tmp_path) if line["kind"] == "listen"]


async def play(
    sink: HistorySink,
    *,
    started: float,
    ended: float,
    identified: Sequence[tuple[float, NowPlayingSnapshot, bool]] = (),
    side_ended: bool = False,
) -> None:
    """One track, from its start through whatever named it to its end."""
    await sink.handle(TrackStarted(occurred_at=moment(started)))
    for at, playing, corrects in identified:
        await sink.handle(
            TrackIdentified(
                occurred_at=moment(at), now_playing=playing, corrects=corrects
            )
        )
    await sink.handle(TrackEnded(occurred_at=moment(ended), side_ended=side_ended))


# -- what a line contains -----------------------------------------------------


async def test_a_played_track_is_written_when_it_ends(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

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
    assert listen["match_similarity"] == 94.0
    assert listen["corrected"] is False


async def test_nothing_is_written_while_a_track_is_still_playing(
    tmp_path: Path,
) -> None:
    sink = a_sink(tmp_path)

    await sink.handle(TrackStarted(occurred_at=moment(0)))
    await sink.handle(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    assert listens(tmp_path) == []


async def test_a_track_nothing_identified_is_still_recorded(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

    await play(sink, started=0, ended=120)

    (listen,) = listens(tmp_path)
    assert listen["release"] is None
    assert listen["track"] is None
    assert listen["anchored_by"] is None


async def test_a_track_advanced_onto_from_the_tracklist_says_so(
    tmp_path: Path,
) -> None:
    sink = a_sink(tmp_path)

    await play(
        sink,
        started=0,
        ended=100,
        identified=[(0, snapshot(fingerprint=None), False)],
    )

    assert listens(tmp_path)[0]["anchored_by"] == "tracklist"


async def test_the_side_ending_is_carried_onto_its_last_track(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

    await play(sink, started=0, ended=100, side_ended=True)

    assert listens(tmp_path)[0]["ended_side"] is True


# -- where a track starts -----------------------------------------------------


async def test_a_fingerprint_anchors_the_start_before_the_answer_arrived(
    tmp_path: Path,
) -> None:
    """The offset is measured against the clip, so the start is where the
    identification puts it, never the moment it came back."""
    sink = a_sink(tmp_path)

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
    sink = a_sink(tmp_path)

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


# -- corrections --------------------------------------------------------------


async def test_a_missed_segue_becomes_two_tracks(tmp_path: Path) -> None:
    """The overrun check identifies again mid-track and gets back the next
    track, started 30s ago: the boundary nothing detected."""
    sink = a_sink(tmp_path)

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
    sink = a_sink(tmp_path)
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
    """An answer about a moment outside the written track is about some
    other track, and rewriting this one would name it wrongly."""
    sink = a_sink(tmp_path)
    await play(sink, started=0, ended=100)

    await sink.handle(
        TrackIdentified(occurred_at=moment(300), now_playing=snapshot(), corrects=True)
    )

    assert listens(tmp_path)[0]["release"] is None


# -- sides --------------------------------------------------------------------


async def test_a_side_is_recorded_with_the_tracks_it_held(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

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
        PlaybackEnded(occurred_at=moment(410), ending=SideEnded(release_id=1, side="A"))
    )

    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["listens"] == 2
    assert playback["side"] == "A"
    assert playback["release"]["title"] == "Spirit of Eden"
    assert playback["ended_side"] is True


async def test_a_side_nothing_identified_is_still_recorded(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

    await sink.handle(PlaybackStarted(occurred_at=moment(0)))
    await play(sink, started=5, ended=100)
    await sink.handle(PlaybackEnded(occurred_at=moment(110)))

    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["release"] is None
    assert playback["listens"] == 1


# -- files --------------------------------------------------------------------


async def test_lines_go_to_the_month_the_track_started_in(tmp_path: Path) -> None:
    sink = a_sink(tmp_path)

    await play(sink, started=0, ended=100)

    assert [path.name for path in (tmp_path / "history").iterdir()] == ["2026-08.jsonl"]


async def test_a_shutdown_writes_down_the_side_still_playing(
    tmp_path: Path,
) -> None:
    sink = a_sink(tmp_path)

    await sink.handle(PlaybackStarted(occurred_at=moment(0)))
    await sink.handle(TrackStarted(occurred_at=moment(2)))
    await sink.handle(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )
    await sink.stop()

    (listen,) = listens(tmp_path)
    assert listen["ended_at"] == "2026-08-08T20:14:05Z"
    assert listen["ended_side"] is False
    (playback,) = [line for line in lines(tmp_path) if line["kind"] == "playback"]
    assert playback["listens"] == 1
    assert playback["ended_at"] == "2026-08-08T20:14:05Z"


# -- what the events come to, before any file --------------------------------


def test_nothing_settles_until_a_track_ends() -> None:
    ledger = Ledger()

    writes = ledger.apply(PlaybackStarted(occurred_at=moment(0)))
    writes += ledger.apply(TrackStarted(occurred_at=moment(2)))
    writes += ledger.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    assert writes == []


def test_a_track_ending_settles_one_listen_from_where_it_started() -> None:
    ledger = Ledger()
    ledger.apply(TrackStarted(occurred_at=moment(0)))
    ledger.apply(
        TrackIdentified(
            occurred_at=moment(5),
            now_playing=snapshot(play_offset_ms=5_000),
            corrects=False,
        )
    )

    (write,) = ledger.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    assert isinstance(write, AppendListen)
    assert write.listen.started_at == moment(0)
    assert write.listen.identity is not None
    assert write.listen.identity.title == "Eden"
    assert write.listen.seconds == 200


def test_a_late_identification_settles_as_a_replacement_of_what_was_written() -> None:
    ledger = Ledger()
    ledger.apply(TrackStarted(occurred_at=moment(0)))
    (written,) = ledger.apply(TrackEnded(occurred_at=moment(200), side_ended=False))

    (write,) = ledger.apply(
        TrackIdentified(
            occurred_at=moment(210),
            now_playing=snapshot(play_offset_ms=100_000),
            corrects=True,
        )
    )

    assert isinstance(written, AppendListen)
    assert isinstance(write, Replace)
    assert write.old == written.listen
    assert write.new.identity is not None
    assert write.new.identity.title == "Eden"
    assert write.new.corrected is True


def test_closing_settles_the_track_and_the_side_still_playing() -> None:
    ledger = Ledger()
    ledger.apply(PlaybackStarted(occurred_at=moment(0)))
    ledger.apply(TrackStarted(occurred_at=moment(2)))
    ledger.apply(
        TrackIdentified(occurred_at=moment(5), now_playing=snapshot(), corrects=False)
    )

    listen, playback = ledger.close()

    assert isinstance(listen, AppendListen) and isinstance(playback, AppendPlayback)
    assert listen.listen.ended_at == playback.playback.ended_at == moment(5)
    assert playback.playback.listens == 1
    assert ledger.close() == []
