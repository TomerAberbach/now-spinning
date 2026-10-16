import asyncio
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import get_args
from zoneinfo import ZoneInfo

import pytest

from now_spinning.collection.collection import InMemoryCollection
from now_spinning.collection.places import Place, PlaceCache, PlaceLocator
from now_spinning.collection.release import (
    PRESSED_BY,
    Company,
    Personnel,
    Release,
    Track,
    VinylFormat,
)
from now_spinning.history import History, HistoryReader, ReleasePlays
from now_spinning.history.lines import (
    ListenLine,
    PlaybackLine,
    write_listen,
    write_playback,
)
from now_spinning.notify.eink.idle import (
    QUIET,
    ROTATION,
    IdleScreens,
    IdleSlot,
    clock_screen,
    collection_screen,
    connections_screen,
    decades_screen,
    distance_screen,
    genres_screen,
    listening_screen,
    most_played_screen,
    night_left,
    origins_screen,
    recently_played,
    slot_of,
    slots_after,
    trace_screen,
)
from now_spinning.notify.eink.screen import (
    Arc,
    CardScreen,
    ClockScreen,
    CollectionScreen,
    ConnectionsScreen,
    DecadeBar,
    DecadesScreen,
    DistanceScreen,
    Drawable,
    GenreBand,
    GenresScreen,
    IdleDrawable,
    ListeningScreen,
    MostPlayedRow,
    MostPlayedScreen,
    Origin,
    OriginsScreen,
    ReleaseLine,
    Stage,
    StatusKind,
    StatusScreen,
    TraceScreen,
)
from now_spinning.units import Units
from tests import fakes

RECORD_LINE = ReleaseLine(artist="Talk Talk", title="Spirit of Eden")
LISTENING_SCREEN = ListeningScreen("1 hour", None, date(2026, 1, 1), (60,))
DISTANCE_SCREEN = DistanceScreen("1 mile of groove since January 1", None)
TRACE_SCREEN = TraceScreen("Moanin'", None, ((0.0, 1.0),) * 3)
CLOCK_SCREEN = ClockScreen(
    "Mostly at night since January 1", None, (60,) + (0,) * 23, 30
)
CONNECTIONS_SCREEN = ConnectionsScreen(
    "2 of 2 records share a credit with another",
    None,
    2,
    (Arc(0, 1, shared=1, marked=True),),
    (),
)
COLLECTION_SCREEN = CollectionScreen("1 of 1 record played since January 1", None, (1,))
GENRES_SCREEN = GenresScreen(
    "Jazz led 1 of 1 week since January 1",
    None,
    date(2026, 1, 1),
    (GenreBand("Jazz", (60, 0, 0)),),
)
MOST_PLAYED_SCREEN = MostPlayedScreen(
    "Most played in January", None, (MostPlayedRow("A", "B", 1),)
)
DECADES_SCREEN = DecadesScreen(
    "All the 1950s since January 1", None, (DecadeBar("1950s", 60, "1 h"),)
)
ORIGINS_SCREEN = OriginsScreen(
    "Moanin'",
    "Art Blakey",
    (Origin("RTI", (Stage.PRESSED,), Place(34.2, -119.0)),),
    None,
)


def test_every_idle_screen_has_a_slot_of_its_own() -> None:
    screens = (
        LISTENING_SCREEN,
        DISTANCE_SCREEN,
        TRACE_SCREEN,
        CLOCK_SCREEN,
        DECADES_SCREEN,
        CONNECTIONS_SCREEN,
        COLLECTION_SCREEN,
        GENRES_SCREEN,
        MOST_PLAYED_SCREEN,
        ORIGINS_SCREEN,
    )

    assert {type(screen) for screen in screens} == set(get_args(IdleDrawable))
    assert [slot_of(screen) for screen in screens] == list(ROTATION)


@pytest.mark.parametrize(
    "showing,slots",
    [
        (LISTENING_SCREEN, (*ROTATION[1:], IdleSlot.LISTENING)),
        (DISTANCE_SCREEN, (*ROTATION[2:], *ROTATION[:2])),
        (TRACE_SCREEN, (*ROTATION[3:], *ROTATION[:3])),
        (CLOCK_SCREEN, (*ROTATION[4:], *ROTATION[:4])),
        (DECADES_SCREEN, (*ROTATION[5:], *ROTATION[:5])),
        (CONNECTIONS_SCREEN, (*ROTATION[6:], *ROTATION[:6])),
        (COLLECTION_SCREEN, (*ROTATION[7:], *ROTATION[:7])),
        (GENRES_SCREEN, (*ROTATION[8:], *ROTATION[:8])),
        (MOST_PLAYED_SCREEN, (IdleSlot.ORIGINS, *ROTATION[:9])),
        (ORIGINS_SCREEN, ROTATION),
        (StatusScreen(StatusKind.END_OF_SIDE), ROTATION),
        (
            StatusScreen(StatusKind.END_OF_SIDE, suggestion_line=RECORD_LINE),
            ROTATION,
        ),
        (None, ROTATION),
    ],
    ids=[
        "listening",
        "distance",
        "trace",
        "clock",
        "decades",
        "connections",
        "collection",
        "genres",
        "most played",
        "origins",
        "end of side",
        "end of record",
        "nothing",
    ],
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
        release_title="Spirit of Eden",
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
"""Los Angeles, which an hour and a half of 12-inch records is about as far
from as Inglewood."""

YESTERDAY = NOW - timedelta(days=1)

A_TWELVE_INCH = Release(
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


def test_a_city_the_groove_would_reach_from_home_is_named() -> None:
    screen = _distance_screen([fakes.playback_line(YESTERDAY, hours=11)], home=HOME)

    assert screen.subheading is not None
    assert screen.subheading.startswith(
        "22,000 turns of the platter, far enough to reach "
    )
    assert screen.subheading.endswith("!")


def test_the_distance_is_written_in_the_units_asked_for() -> None:
    screen = _distance_screen(
        [fakes.playback_line(YESTERDAY, hours=21)], home=None, units=Units.METRIC
    )

    assert screen.heading == "27 kilometers of groove since October 1"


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


def test_a_history_with_no_side_played_has_nothing_played() -> None:
    screen = _distance_screen([], home=None)

    assert screen == DistanceScreen("Nothing spun since October 1", None)


def test_an_empty_history_has_no_distance_screen() -> None:
    assert distance_screen(History(), [A_TWELVE_INCH], None, NOW, UTC) is None


def test_the_decades_are_the_minutes_by_the_year_each_record_came_out() -> None:
    screen = _decades_screen(
        fakes.listen_line(YESTERDAY, minutes=150, release_id=1959),
        fakes.listen_line(YESTERDAY, minutes=30, release_id=1957),
        fakes.listen_line(YESTERDAY, minutes=40, release_id=1975),
    )

    assert screen == DecadesScreen(
        heading="Mostly the 1950s since October 1",
        subheading="Music from 1959 was heard most, for 2 h 30 min.",
        bars=(
            DecadeBar("1950s", 180, "3 h"),
            DecadeBar("1960s", 0, ""),
            DecadeBar("1970s", 40, "40 min"),
        ),
    )


def test_one_decade_listened_to_is_all_of_it() -> None:
    screen = _decades_screen(fakes.listen_line(YESTERDAY, minutes=40, release_id=1975))

    assert screen.heading == "All the 1970s since October 1"


def test_a_decade_short_of_half_is_more_than_any_other() -> None:
    screen = _decades_screen(
        fakes.listen_line(YESTERDAY, minutes=40, release_id=1959),
        fakes.listen_line(YESTERDAY, minutes=30, release_id=1975),
        fakes.listen_line(YESTERDAY, minutes=30, release_id=1985),
    )

    assert screen.heading == ("More of the 1950s than any other decade since October 1")


def test_a_listen_before_the_year_or_of_a_record_with_no_year_is_left_out() -> None:
    long_ago = datetime(2024, 1, 1, tzinfo=UTC)
    history = History(
        began_at=long_ago,
        listens=(
            fakes.listen_line(long_ago, minutes=60, release_id=1959),
            fakes.listen_line(YESTERDAY, minutes=60, release_id=1),
            fakes.listen_line(YESTERDAY, minutes=40, release_id=1975),
        ),
    )

    screen = decades_screen(history, DATED_RELEASES, NOW, UTC)

    assert screen is not None
    assert screen.bars == (DecadeBar("1970s", 40, "40 min"),)
    assert screen.heading == "All the 1970s in the past year"


def test_nothing_from_a_dated_record_has_no_decades_screen() -> None:
    history = History(
        began_at=YESTERDAY,
        listens=(fakes.listen_line(YESTERDAY, minutes=60, release_id=1),),
    )

    assert decades_screen(history, DATED_RELEASES, NOW, UTC) is None
    assert decades_screen(History(), DATED_RELEASES, NOW, UTC) is None


def test_the_trace_is_each_track_of_the_last_record_a_second_at_a_time(
    tmp_path: Path,
) -> None:
    _write_journal(tmp_path / "20261013-200000-art-blakey-moanin.jsonl", [60, 45, 90])

    screen = trace_screen(tmp_path)

    assert screen is not None
    assert screen.heading == "Moanin'"
    assert screen.subheading == "Art Blakey. A line a track, rising with its level."
    assert len(screen.lines) == 3
    assert max(level for line in screen.lines for level in line) == 1.0


def test_the_newest_journal_holding_a_record_is_traced(tmp_path: Path) -> None:
    _write_journal(tmp_path / "20261013-200000-older.jsonl", [60] * 3, title="Old")
    _write_journal(tmp_path / "20261014-200000-newer.jsonl", [40] * 3, title="New")
    _write_journal(tmp_path / "20261015-200000.jsonl", [40, 40], release=False)

    screen = trace_screen(tmp_path)

    assert screen is not None
    assert screen.heading == "New"


def test_the_quiet_at_either_end_of_a_track_is_left_off_its_line(
    tmp_path: Path,
) -> None:
    _write_journal(tmp_path / "20261013-200000.jsonl", [70] * 3, quiet_ends_s=10)

    screen = trace_screen(tmp_path)

    assert screen is not None
    for line in screen.lines:
        assert len(line) < 70
        assert line[0] >= QUIET and line[-1] >= QUIET


def test_a_journal_late_in_a_long_process_is_traced_from_its_own_start(
    tmp_path: Path,
) -> None:
    three_weeks_s = 21 * 24 * 3600
    _write_journal(
        tmp_path / "20261013-200000.jsonl", [60, 45, 90], began_t=three_weeks_s
    )

    screen = trace_screen(tmp_path)

    assert screen is not None
    assert len(screen.lines) == 3


def test_a_journal_of_too_few_tracks_has_no_trace(tmp_path: Path) -> None:
    _write_journal(tmp_path / "20261013-200000.jsonl", [60, 20, 60])

    assert trace_screen(tmp_path) is None


def _write_journal(
    path: Path,
    tracks_s: list[int],
    *,
    release: bool = True,
    title: str = "Moanin'",
    quiet_ends_s: int = 0,
    began_t: int = 10,
) -> None:
    """A record's journal as the process writes one: a levels entry a second
    after each second of 100 ms blocks, and the turntable playing through each
    track with 5 seconds of silence between, the first and last
    ``quiet_ends_s`` of each track at the noise floor."""
    entries: list[dict[str, object]] = []
    if release:
        entries.append(
            {
                "kind": "collection.release",
                "t": 0.0,
                "discogs_id": 1,
                "artist": "Art Blakey",
                "title": title,
                "tracklist": [],
            }
        )
    t = began_t
    for track_s in tracks_s:
        entries.append(_transition(t, "silence", "playing"))
        for second in range(track_s):
            quiet = second < quiet_ends_s or second >= track_s - quiet_ends_s
            level = -80.0 if quiet else -30.0 + (second % 10)
            entries.append(
                {
                    "kind": "levels",
                    "t": t + second + 1.0,
                    "block_ms": 100,
                    "dbfs": [level] * 10,
                }
            )
        t += track_s
        entries.append(_transition(t, "playing", "silence"))
        for second in range(5):
            entries.append(
                {
                    "kind": "levels",
                    "t": t + second + 1.0,
                    "block_ms": 100,
                    "dbfs": [-80.0] * 10,
                }
            )
        t += 5
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))


def _transition(t: float, from_state: str, to_state: str) -> dict[str, object]:
    return {
        "kind": "turntable.transitioned",
        "t": float(t),
        "from_state": from_state,
        "to_state": to_state,
        "level_dbfs": -30.0,
        "floor": -90.0,
        "rule": "test",
    }


def test_the_clock_is_the_minutes_in_each_hour_a_listen_split_across_them() -> None:
    evening = datetime(2026, 10, 13, 19, 40, tzinfo=UTC)
    screen = _clock_screen(fakes.listen_line(evening, minutes=50))

    assert screen.minutes[19] == 20
    assert screen.minutes[20] == 30
    assert sum(screen.minutes) == 50
    assert screen.heading == "Records go on mostly in the evening"
    assert (
        screen.subheading
        == "The busiest hour since October 1 was 8 to 9 pm, with 30 min."
    )


def test_the_hands_show_the_minute_of_the_busiest_hour_played_at_most() -> None:
    day = datetime(2026, 10, 13, 20, tzinfo=UTC)
    screen = _clock_screen(
        fakes.listen_line(day, minutes=50),
        fakes.listen_line(day.replace(minute=30), minutes=11),
    )

    assert screen.hands_at == 20 * 60 + 35


def test_a_listen_across_the_autumn_clock_change_counts_each_minute_once() -> None:
    new_york = ZoneInfo("America/New_York")
    # 01:30 to 01:40 in New York, in the hour the clocks repeat.
    fall_back = datetime(2025, 11, 2, 6, 30, tzinfo=UTC)
    history = History(
        began_at=fall_back - timedelta(days=1),
        listens=(fakes.listen_line(fall_back, minutes=10),),
    )

    screen = clock_screen(history, fall_back + timedelta(days=1), new_york)

    assert screen is not None
    assert screen.minutes[1] == 10
    assert all(minutes >= 0 for minutes in screen.minutes)


def test_a_part_of_the_day_short_of_half_is_most_often() -> None:
    day = datetime(2026, 10, 13, tzinfo=UTC)
    screen = _clock_screen(
        fakes.listen_line(day.replace(hour=9), minutes=40),
        fakes.listen_line(day.replace(hour=14), minutes=30),
        fakes.listen_line(day.replace(hour=19), minutes=30),
    )

    assert screen.heading == "Records go on most often in the morning"


def test_the_small_hours_are_night() -> None:
    screen = _clock_screen(
        fakes.listen_line(datetime(2026, 10, 13, 1, tzinfo=UTC), minutes=40)
    )

    assert screen.heading == "Records go on mostly at night"
    assert (
        screen.subheading
        == "The busiest hour since October 1 was 1 to 2 am, with 40 min."
    )


@pytest.mark.parametrize(
    "hour,span",
    [
        (0, "midnight to 1 am"),
        (11, "11 am to noon"),
        (12, "noon to 1 pm"),
        (23, "11 pm to midnight"),
    ],
)
def test_an_hour_around_midnight_or_noon_is_named_by_it(hour: int, span: str) -> None:
    screen = _clock_screen(
        fakes.listen_line(datetime(2026, 10, 13, hour, tzinfo=UTC), minutes=40)
    )

    assert (
        screen.subheading
        == f"The busiest hour since October 1 was {span}, with 40 min."
    )


def test_nothing_listened_to_in_the_year_has_no_clock_screen() -> None:
    long_ago = datetime(2024, 1, 1, tzinfo=UTC)
    history = History(
        began_at=long_ago, listens=(fakes.listen_line(long_ago, minutes=40),)
    )

    assert clock_screen(history, NOW, UTC) is None
    assert clock_screen(History(), NOW, UTC) is None
    moments = History(
        began_at=YESTERDAY, listens=(fakes.listen_line(YESTERDAY, minutes=0.2),)
    )
    assert clock_screen(moments, NOW, UTC) is None


def _clock_screen(*listens: ListenLine) -> ClockScreen:
    history = History(began_at=datetime(2026, 10, 1, tzinfo=UTC), listens=listens)
    screen = clock_screen(history, NOW, UTC)
    assert screen is not None
    return screen


def test_the_records_played_most_this_month_are_ranked_ties_to_the_last_played() -> (
    None
):
    october = datetime(2026, 10, 2, tzinfo=UTC)
    history = History(
        began_at=datetime(2026, 9, 1, tzinfo=UTC),
        plays={
            1: ReleasePlays(at=(october, october + timedelta(days=1))),
            2: ReleasePlays(
                at=(datetime(2026, 9, 30, tzinfo=UTC), october + timedelta(days=2))
            ),
            3: ReleasePlays(at=(october + timedelta(days=5),)),
            99: ReleasePlays(at=(october,)),
        },
    )

    screen = most_played_screen(
        history, [_release(1), _release(2), _release(3)], NOW, UTC
    )

    assert screen == MostPlayedScreen(
        heading="Most played in October",
        subheading="3 records, 4 plays",
        rows=(
            MostPlayedRow("Record 1", "Artist", 2),
            MostPlayedRow("Record 3", "Artist", 1),
            MostPlayedRow("Record 2", "Artist", 1),
        ),
    )


def test_no_more_than_five_records_are_ranked() -> None:
    history = History(
        began_at=YESTERDAY,
        plays={release_id: ReleasePlays(at=(YESTERDAY,)) for release_id in range(7)},
    )

    screen = most_played_screen(
        history, [_release(release_id) for release_id in range(7)], NOW, UTC
    )

    assert screen is not None
    assert len(screen.rows) == 5
    assert screen.subheading == "7 records, 7 plays"


def test_a_month_with_nothing_played_has_no_most_played_screen() -> None:
    history = History(
        began_at=datetime(2026, 9, 1, tzinfo=UTC),
        plays={1: ReleasePlays(at=(datetime(2026, 9, 30, tzinfo=UTC),))},
    )

    assert most_played_screen(history, [_release(1)], NOW, UTC) is None


def test_each_record_a_name_is_credited_on_joins_the_next_one_it_is_on() -> None:
    blue = _credited(1959, "Kind of Blue", "Bill Evans", "Paul Chambers")
    giant = _credited(1960, "Giant Steps", "Paul Chambers")
    waltz = _credited(1961, "Waltz for Debby", "Bill Evans")
    alone = _credited(1975, "Alone")

    screen = connections_screen([waltz, alone, giant, blue])

    assert screen == ConnectionsScreen(
        heading="3 of 4 records share a credit with another",
        subheading="Paul Chambers is credited on 2, drawn in black.",
        releases=4,
        arcs=(
            Arc(0, 1, shared=1, marked=True),
            Arc(0, 2, shared=1, marked=False),
        ),
        decades=((0, "1950s"), (1, "1960s"), (3, "1970s")),
    )


def test_a_studio_links_records_by_its_discogs_id() -> None:
    studio = Company(discogs_id=7, name="Van Gelder Studio", role="Recorded At")
    first = replace(_credited(1958, "Moanin'"), companies=(studio,))
    second = replace(_credited(1959, "Blue Train"), companies=(studio,))

    screen = connections_screen([first, second])

    assert screen is not None
    assert screen.subheading == "Van Gelder Studio is credited on 2, drawn in black."


def test_records_that_share_no_credit_have_no_connections_screen() -> None:
    assert (
        connections_screen([_credited(1959, "A", "X"), _credited(1960, "B", "Y")])
        is None
    )


def _credited(year: int, title: str, *names: str) -> Release:
    return Release(
        discogs_id=year,
        title=title,
        artist="Artist",
        tracks=(
            Track(
                position="A1",
                title="One",
                personnel=tuple(Personnel(name=name, role="Piano") for name in names),
            ),
        ),
        original_year=year,
    )


def test_the_genres_are_the_minutes_a_week_the_most_listened_in_the_middle() -> None:
    first = datetime(2026, 9, 28, 20, tzinfo=UTC)
    screen = _genres_screen(
        fakes.listen_line(first, minutes=60, release_id=1),
        fakes.listen_line(first + timedelta(days=7), minutes=30, release_id=1),
        fakes.listen_line(first + timedelta(days=7), minutes=40, release_id=2),
        fakes.listen_line(first + timedelta(days=14), minutes=20, release_id=3),
    )

    assert screen.heading == "Jazz led 2 of 3 weeks since September 28"
    assert screen.subheading == (
        "Jazz 73%, Funk / Soul 20%, Pop 7% of the time listened."
    )
    assert [band.genre for band in screen.bands] == ["Funk / Soul", "Jazz", "Pop"]
    jazz = screen.bands[1]
    assert jazz.minutes == (60, 50, 0)
    assert screen.bands[0].minutes == (0, 20, 10)


def test_beyond_five_genres_the_rest_are_one_band() -> None:
    first = datetime(2026, 9, 28, 20, tzinfo=UTC)
    screen = _genres_screen(
        *(
            fakes.listen_line(first, minutes=60 - genre, release_id=10 + genre)
            for genre in range(7)
        ),
        releases=[
            replace(_release(10 + genre), genres=(f"Genre {genre}",))
            for genre in range(7)
        ],
    )

    assert sorted(band.genre for band in screen.bands) == sorted(
        [*(f"Genre {genre}" for genre in range(5)), "Other"]
    )


def test_fewer_than_three_weeks_have_no_genres_screen() -> None:
    history = History(
        began_at=NOW - timedelta(days=10),
        listens=(fakes.listen_line(YESTERDAY, minutes=60),),
    )

    assert genres_screen(history, GENRED, NOW, UTC) is None


def _genres_screen(
    *listens: ListenLine, releases: list[Release] | None = None
) -> GenresScreen:
    history = History(began_at=datetime(2026, 9, 28, tzinfo=UTC), listens=listens)
    screen = genres_screen(history, GENRED if releases is None else releases, NOW, UTC)
    assert screen is not None
    return screen


def test_the_collection_is_each_record_by_its_plays_the_most_played_first() -> None:
    history = History(
        began_at=datetime(2026, 10, 1, tzinfo=UTC),
        plays={
            1: ReleasePlays(at=(YESTERDAY,)),
            2: ReleasePlays(at=(YESTERDAY - timedelta(days=2), YESTERDAY)),
        },
    )

    screen = collection_screen(history, ADDED, NOW, UTC)

    assert screen == CollectionScreen(
        heading="2 of 3 records played since October 1",
        subheading="Record 2 was played most, 2 times.",
        plays=(2, 1, 0),
    )


def test_a_play_before_the_year_is_not_counted() -> None:
    history = History(
        began_at=datetime(2024, 1, 1, tzinfo=UTC),
        plays={2: ReleasePlays(at=(datetime(2024, 6, 1, tzinfo=UTC),))},
    )

    screen = collection_screen(history, ADDED, NOW, UTC)

    assert screen is not None
    assert screen.heading == "None of 3 records played in the past year"
    assert screen.subheading is None
    assert screen.plays == (0, 0, 0)


def test_records_played_most_alike_are_counted_rather_than_named() -> None:
    history = History(
        began_at=datetime(2026, 10, 1, tzinfo=UTC),
        plays={
            1: ReleasePlays(at=(YESTERDAY, YESTERDAY)),
            2: ReleasePlays(at=(YESTERDAY, YESTERDAY)),
        },
    )

    screen = collection_screen(history, ADDED, NOW, UTC)

    assert screen is not None
    assert screen.subheading == "2 records were played most, 2 times each."


def test_an_empty_collection_has_no_collection_screen() -> None:
    history = History(began_at=YESTERDAY)

    assert collection_screen(history, [], NOW, UTC) is None
    assert collection_screen(History(), ADDED, NOW, UTC) is None


def _decades_screen(*listens: ListenLine) -> DecadesScreen:
    history = History(began_at=datetime(2026, 10, 1, tzinfo=UTC), listens=listens)
    screen = decades_screen(history, DATED_RELEASES, NOW, UTC)
    assert screen is not None
    return screen


DATED_RELEASES = [
    A_TWELVE_INCH,
    *(
        Release(
            discogs_id=year,
            title=f"From {year}",
            artist="Artist",
            tracks=(Track(position="A1", title="One"),),
            original_year=year,
        )
        for year in (1957, 1959, 1975, 1985)
    ),
]
"""Each but ``A_TWELVE_INCH`` numbered by the year it came out."""


def _distance_screen(
    playbacks: list[PlaybackLine],
    *,
    home: Place | None,
    began_at: datetime = datetime(2026, 10, 1, tzinfo=UTC),
    units: Units = Units.IMPERIAL,
) -> DistanceScreen:
    history = History(began_at=began_at, playbacks=tuple(playbacks))
    screen = distance_screen(history, [A_TWELVE_INCH], home, NOW, UTC, units=units)
    assert screen is not None
    return screen


NASHVILLE = Place(latitude=36.1425, longitude=-86.7714)
HACKENSACK = Place(latitude=40.8845, longitude=-74.0578)
NEW_YORK = Place(latitude=40.7128, longitude=-74.006)
URP = Company(discogs_id=21, name="United Record Pressing", role=PRESSED_BY)
VAN_GELDER = Company(discogs_id=22, name="Van Gelder Studio", role="Recorded At")
VAN_GELDER_CUT = replace(VAN_GELDER, role="Lacquer Cut At")
A_AND_R = Company(discogs_id=23, name="A&R Studios", role="Mixed At")
PUBLISHER = Company(discogs_id=24, name="Blue Note Records Inc.", role="Published By")


def test_each_company_is_one_origin_with_its_stages_in_making_order() -> None:
    release = _release(1, URP, VAN_GELDER_CUT, VAN_GELDER, A_AND_R, PUBLISHER)
    places = {21: NASHVILLE, 22: HACKENSACK, 23: NEW_YORK, 24: NEW_YORK}

    screen = origins_screen(release, places, HOME)

    assert screen == OriginsScreen(
        title="Record 1",
        artist="Artist",
        origins=(
            Origin("Van Gelder Studio", (Stage.RECORDED, Stage.CUT), HACKENSACK),
            Origin("A&R Studios", (Stage.MIXED,), NEW_YORK),
            Origin("United Record Pressing", (Stage.PRESSED,), NASHVILLE),
        ),
        home=HOME,
    )


def test_a_company_not_placed_is_left_off() -> None:
    screen = origins_screen(_release(1, URP, VAN_GELDER), {21: NASHVILLE}, None)

    assert screen is not None
    assert [origin.company for origin in screen.origins] == ["United Record Pressing"]


def test_a_record_with_nothing_placed_has_no_origins_screen() -> None:
    assert origins_screen(_release(1, URP, PUBLISHER), {24: NEW_YORK}, None) is None


def test_the_records_played_are_the_latest_first() -> None:
    history = History(
        began_at=NOW - timedelta(days=30),
        plays={
            1: ReleasePlays(at=(NOW - timedelta(days=20), NOW - timedelta(days=1))),
            2: ReleasePlays(at=(NOW - timedelta(days=3),)),
            3: ReleasePlays(at=(NOW - timedelta(days=2),)),
        },
    )

    played = recently_played(history, [_release(1), _release(2), _release(3)], count=2)

    assert [release.discogs_id for release in played] == [1, 3]


async def test_the_origins_come_from_the_places_known_and_the_rest_are_looked_up(
    tmp_path: Path,
) -> None:
    side = (fakes.ENDED_RELEASE, NOW - timedelta(hours=2), NOW - timedelta(hours=1))
    write_playback(tmp_path, fakes.history_playback(*side))
    write_listen(tmp_path, fakes.history_listen(*side))
    PlaceCache(tmp_path / "places.json").remember({URP.discogs_id: NASHVILLE})
    contacts = fakes.ScriptedContacts({VAN_GELDER.discogs_id: "Hackensack"})
    idle_screens = IdleScreens(
        history_reader=HistoryReader(tmp_path),
        collection=InMemoryCollection(
            [_release(fakes.ENDED_RELEASE.discogs_id, URP, VAN_GELDER)]
        ),
        locator=PlaceLocator(
            PlaceCache(tmp_path / "places.json"),
            contact_source=contacts,
            geocoder=fakes.ScriptedGeocoder({"Hackensack": HACKENSACK}),
        ),
        wall_clock=lambda: NOW,
        zone=UTC,
    )

    first = await idle_screens.next_screen(MOST_PLAYED_SCREEN)
    later = first
    try:
        async with asyncio.timeout(2):
            while later == first:
                await asyncio.sleep(0.01)
                later = await idle_screens.next_screen(MOST_PLAYED_SCREEN)
    finally:
        await idle_screens.aclose()

    assert isinstance(first, OriginsScreen)
    assert [origin.place for origin in first.origins] == [NASHVILLE]
    assert isinstance(later, OriginsScreen)
    assert [origin.place for origin in later.origins] == [HACKENSACK, NASHVILLE]


def _release(discogs_id: int, *companies: Company) -> Release:
    return Release(
        discogs_id=discogs_id,
        title=f"Record {discogs_id}",
        artist="Artist",
        tracks=(Track(position="A1", title="One"),),
        companies=companies,
    )


ADDED = [_release(1), _release(3), _release(2)]


GENRED = [
    replace(_release(1), genres=("Jazz",)),
    replace(_release(2), genres=("Jazz", "Funk / Soul")),
    replace(_release(3), genres=("Funk / Soul", "Pop")),
]
"""Record 2 is shared between two genres, and record 3 too."""
