from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from now_spinning.history import History, HistoryReader
from now_spinning.history.lines import ListenLine, write_playback, write_suggestion
from now_spinning.notify.eink.idle import (
    ROTATION,
    IdleMemory,
    IdleScreens,
    IdleSlot,
    LastRecord,
    listening_screen,
    night_left,
    slots_after,
)
from now_spinning.notify.eink.screen import (
    CardScreen,
    CoverScreen,
    Drawable,
    ListeningScreen,
    RecordLine,
    StatusKind,
    StatusScreen,
)
from now_spinning.playback import (
    NowPlayingSnapshot,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    SuggestedRelease,
    TrackIdentified,
    TrackInfo,
)
from tests import fakes

RECORD_LINE = RecordLine(artist="Talk Talk", title="Spirit of Eden")
LISTENING_SCREEN = ListeningScreen("1 hour", None, date(2026, 1, 1), (60,))
COVER_SCREEN = CoverScreen(Path("cover.png"), RECORD_LINE)


@pytest.mark.parametrize(
    "showing,slots",
    [
        (LISTENING_SCREEN, (IdleSlot.COVER, IdleSlot.LISTENING)),
        (COVER_SCREEN, (IdleSlot.LISTENING, IdleSlot.COVER)),
        (
            StatusScreen(StatusKind.END_OF_SIDE),
            (IdleSlot.COVER, IdleSlot.LISTENING),
        ),
        (
            StatusScreen(StatusKind.END_OF_SIDE, suggestion_line=RECORD_LINE),
            (IdleSlot.LISTENING, IdleSlot.COVER),
        ),
        (None, (IdleSlot.COVER, IdleSlot.LISTENING)),
    ],
    ids=["listening", "cover", "end of side", "end of record", "nothing"],
)
def test_the_rotation_runs_in_a_fixed_cycle(
    showing: Drawable | None, slots: tuple[IdleSlot, ...]
) -> None:
    assert slots_after(showing) == slots


RELEASE = ReleaseInfo(
    discogs_id=1, artist="Talk Talk", title="Spirit of Eden", cover_image=None
)
OTHER_RELEASE = ReleaseInfo(
    discogs_id=2, artist="Bill Evans", title="Explorations", cover_image=None
)
SUGGESTION = SuggestedRelease(
    release=ReleaseInfo(
        discogs_id=3, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
    ),
    shared=(),
)
AT = datetime(2026, 10, 10, 22, 41, tzinfo=UTC)


@pytest.mark.parametrize(
    "ending",
    [
        SideEnded(RELEASE, "A", suggestion=SUGGESTION),
        RecordEnded(RELEASE, "B", suggestion=SUGGESTION),
    ],
    ids=["a side", "a record"],
)
def test_an_ending_is_the_last_record_with_its_suggestion(
    ending: SideEnded | RecordEnded,
) -> None:
    memory = IdleMemory().after(fakes.ended_playback(AT, ending))

    assert memory.last_record == LastRecord(RELEASE.discogs_id, SUGGESTION)


def test_a_lift_keeps_the_suggestion_made_after_the_record_lifted() -> None:
    memory = (
        IdleMemory()
        .after(fakes.ended_playback(AT, SideEnded(RELEASE, "A", suggestion=SUGGESTION)))
        .after(_identified(RELEASE))
        .after(fakes.ended_playback(AT + timedelta(minutes=5)))
    )

    assert memory.last_record == LastRecord(RELEASE.discogs_id, SUGGESTION)


def test_a_lift_drops_the_suggestion_made_after_another_record() -> None:
    memory = (
        IdleMemory()
        .after(fakes.ended_playback(AT, SideEnded(RELEASE, "A", suggestion=SUGGESTION)))
        .after(_identified(OTHER_RELEASE))
        .after(fakes.ended_playback(AT + timedelta(minutes=5)))
    )

    assert memory.last_record == LastRecord(OTHER_RELEASE.discogs_id)


def test_a_lift_with_nothing_identified_leaves_the_last_record() -> None:
    ended_memory = IdleMemory().after(fakes.ended_playback(AT, SideEnded(RELEASE, "A")))

    lifted_memory = ended_memory.after(fakes.ended_playback(AT + timedelta(hours=1)))

    assert lifted_memory.last_record == ended_memory.last_record


def test_an_unsettled_identification_names_no_record() -> None:
    memory = IdleMemory().after(_identified(RELEASE, settled=False))

    assert memory.playing_id is None


def _identified(release: ReleaseInfo, *, settled: bool = True) -> TrackIdentified:
    return TrackIdentified(
        occurred_at=AT,
        now_playing=NowPlayingSnapshot(
            release=release,
            track=TrackInfo(
                side="A", position="A1", index=1, title="The Rainbow", duration_ms=None
            ),
            play_offset_ms=0,
            fingerprint_id=None,
            match_similarity=None,
            next_track=None,
            settled=settled,
        ),
    )


def test_the_history_recalls_the_last_record_with_the_suggestion_after_it(
    tmp_path: Path,
) -> None:
    write_playback(
        tmp_path, fakes.history_playback(RELEASE, AT - timedelta(minutes=20), AT)
    )
    write_suggestion(tmp_path, SUGGESTION.release, after_release=RELEASE, at=AT)

    memory = IdleScreens(history_reader=HistoryReader(tmp_path)).recalled()

    assert memory == IdleMemory(
        last_record=LastRecord(
            RELEASE.discogs_id, SuggestedRelease(release=SUGGESTION.release, shared=())
        )
    )


def test_a_suggestion_after_an_earlier_record_is_not_recalled(
    tmp_path: Path,
) -> None:
    write_suggestion(tmp_path, SUGGESTION.release, after_release=OTHER_RELEASE, at=AT)
    write_playback(
        tmp_path, fakes.history_playback(RELEASE, AT, AT + timedelta(hours=1))
    )

    memory = IdleScreens(history_reader=HistoryReader(tmp_path)).recalled()

    assert memory == IdleMemory(last_record=LastRecord(RELEASE.discogs_id))


def test_an_empty_history_recalls_no_record(tmp_path: Path) -> None:
    memory = IdleScreens(history_reader=HistoryReader(tmp_path)).recalled()

    assert memory == IdleMemory()


def test_nothing_is_recalled_without_a_history() -> None:
    assert IdleScreens().recalled() is None


NOW = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
"""A Wednesday."""


def test_the_listening_grid_spans_a_year_of_weeks_through_today() -> None:
    screen = _listening_screen([], began_at=NOW - timedelta(days=900))

    assert screen.first_day == date(2025, 10, 13)
    assert screen.first_day.weekday() == 0
    assert len(screen.minutes) == 52 * 7 + 3
    assert screen.heading == "Nothing spun in the past year"
    assert screen.subheading is None


def test_a_listen_counts_toward_the_day_it_began() -> None:
    screen = _listening_screen(
        [
            fakes.listen_line(NOW - timedelta(days=1), minutes=30),
            fakes.listen_line(NOW, minutes=90),
        ],
        began_at=NOW - timedelta(days=900),
    )

    assert screen.minutes[-2:] == (30, 90)
    assert screen.heading == "2 hours of spinning in the past year"
    assert screen.subheading == (
        "2 days with a record on. The busiest was October 14 with 1 h 30 min."
    )


def test_a_history_younger_than_a_year_draws_from_the_day_it_began() -> None:
    screen = _listening_screen(
        [fakes.listen_line(NOW, minutes=1)], began_at=NOW - timedelta(days=10)
    )

    assert screen.first_day == date(2026, 10, 4)
    assert len(screen.minutes) == 11
    assert screen.heading == "1 minute of spinning since October 4"


def test_an_empty_history_has_no_listening_screen() -> None:
    assert listening_screen(History(), NOW, UTC) is None


def _listening_screen(
    listens: list[ListenLine], *, began_at: datetime
) -> ListeningScreen:
    screen = listening_screen(
        History(began_at=began_at, listens=tuple(listens)), NOW, UTC
    )
    assert screen is not None
    return screen


@pytest.mark.parametrize(
    "hour,start_hour,end_hour,left",
    [
        (1, 0, 7, timedelta(hours=6)),
        (7, 0, 7, None),
        (23, 0, 7, None),
        (23, 22, 6, timedelta(hours=7)),
        (3, 22, 6, timedelta(hours=3)),
        (12, 22, 6, None),
        (3, 5, 5, None),
    ],
    ids=[
        "inside",
        "at its end",
        "before it",
        "across midnight, before it",
        "across midnight, after it",
        "across midnight, outside",
        "no night",
    ],
)
def test_the_night_has_until_its_end_hour_left(
    hour: int, start_hour: int, end_hour: int, left: timedelta | None
) -> None:
    at = datetime(2026, 10, 12, hour, 0, tzinfo=UTC)

    assert night_left(at, UTC, start_hour=start_hour, end_hour=end_hour) == left


def test_a_card_is_not_an_idle_screen() -> None:
    card_screen = CardScreen(
        title="Eden",
        artist="Talk Talk",
        album="Spirit of Eden",
        side="A",
        number="2",
        progress=None,
        next_track=None,
    )

    assert slots_after(card_screen) == ROTATION


@pytest.mark.parametrize(
    "at,left",
    [
        (datetime(2026, 3, 8, 6, 0, tzinfo=UTC), timedelta(hours=5)),
        (datetime(2026, 11, 1, 5, 0, tzinfo=UTC), timedelta(hours=7)),
    ],
    ids=["clocks forward", "clocks back"],
)
def test_a_clock_change_inside_the_night_moves_its_end_by_the_change(
    at: datetime, left: timedelta
) -> None:
    zone = ZoneInfo("America/New_York")

    assert night_left(at, zone, start_hour=0, end_hour=7) == left
