from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from now_spinning.collection.places import Place
from now_spinning.collection.release import Release, Track, VinylFormat
from now_spinning.history import History
from now_spinning.history.lines import ListenLine, PlaybackLine
from now_spinning.notify.eink.idle import (
    ROTATION,
    IdleSlot,
    distance_screen,
    listening_screen,
    night_left,
    slots_after,
)
from now_spinning.notify.eink.screen import (
    CardScreen,
    DistanceScreen,
    Drawable,
    ListeningScreen,
    RecordLine,
    StatusKind,
    StatusScreen,
)
from tests import fakes

RECORD_LINE = RecordLine(artist="Talk Talk", title="Spirit of Eden")
LISTENING_SCREEN = ListeningScreen("1 hour", None, date(2026, 1, 1), (60,))
DISTANCE_SCREEN = DistanceScreen("1 mile of groove since January 1", None)


@pytest.mark.parametrize(
    "showing,slots",
    [
        (LISTENING_SCREEN, (IdleSlot.DISTANCE, IdleSlot.LISTENING)),
        (DISTANCE_SCREEN, (IdleSlot.LISTENING, IdleSlot.DISTANCE)),
        (StatusScreen(StatusKind.END_OF_SIDE), ROTATION),
        (
            StatusScreen(StatusKind.END_OF_SIDE, suggestion_line=RECORD_LINE),
            ROTATION,
        ),
        (None, ROTATION),
    ],
    ids=["listening", "distance", "end of side", "end of record", "nothing"],
)
def test_the_rotation_runs_in_a_fixed_cycle(
    showing: Drawable | None, slots: tuple[IdleSlot, ...]
) -> None:
    assert slots_after(showing) == slots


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


HOME = Place(latitude=34.0522, longitude=-118.2437)
"""Los Angeles, which an hour and a half of LPs is about as far from as
Inglewood."""

YESTERDAY = NOW - timedelta(days=1)

AN_LP = Release(
    discogs_id=1,
    title="Spirit of Eden",
    artist="Talk Talk",
    tracks=(Track(position="A1", title="The Rainbow"),),
    formats=(VinylFormat(sides=2),),
)


def test_the_distance_names_its_window_and_the_turns() -> None:
    screen = _distance_screen([fakes.playback_line(YESTERDAY, hours=21)], home=None)

    assert screen == DistanceScreen(
        heading="17 miles of groove since October 1",
        subheading="42,000 turns of the platter.",
    )


def test_a_city_about_as_far_from_home_is_named() -> None:
    screen = _distance_screen([fakes.playback_line(YESTERDAY, hours=11)], home=HOME)

    assert screen.subheading is not None
    assert screen.subheading.startswith(
        "22,000 turns of the platter, far enough to reach "
    )
    assert screen.subheading.endswith("!")


def test_a_short_distance_is_given_to_a_tenth_of_a_mile() -> None:
    screen = _distance_screen([fakes.playback_line(YESTERDAY, hours=1)], home=None)

    assert screen.heading == "0.8 miles of groove since October 1"


def test_a_history_begun_in_another_year_names_the_year() -> None:
    screen = _distance_screen(
        [fakes.playback_line(YESTERDAY, hours=1)],
        home=None,
        began_at=datetime(2025, 12, 30, tzinfo=UTC),
    )

    assert screen.heading.endswith("since December 30, 2025")


def test_a_history_with_no_side_played_has_nothing_spun() -> None:
    screen = _distance_screen([], home=None)

    assert screen == DistanceScreen("Nothing spun since October 1", None)


def test_an_empty_history_has_no_distance_screen() -> None:
    assert distance_screen(History(), [AN_LP], None, NOW, UTC) is None


def _distance_screen(
    playbacks: list[PlaybackLine],
    *,
    home: Place | None,
    began_at: datetime = datetime(2026, 10, 1, tzinfo=UTC),
) -> DistanceScreen:
    history = History(began_at=began_at, playbacks=tuple(playbacks))
    screen = distance_screen(history, [AN_LP], home, NOW, UTC)
    assert screen is not None
    return screen
