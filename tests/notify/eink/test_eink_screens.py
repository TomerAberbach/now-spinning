from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from random import Random
from typing import Any, cast

import pytest

pytest.importorskip("PIL")

from PIL.Image import Image
from PIL.Image import new as new_image
from PIL.ImageDraw import Draw

from now_spinning.config import EinkConfig
from now_spinning.history import History
from now_spinning.notify.eink.draw.typeset import Typesetter
from now_spinning.notify.eink.idle import listening_screen
from now_spinning.notify.eink.render import FrameRenderer
from now_spinning.notify.eink.screen import (
    Arc,
    BlankScreen,
    ClockScreen,
    CollectionScreen,
    ConnectionsScreen,
    DecadeBar,
    DecadesScreen,
    DistanceScreen,
    Drawable,
    GenreBand,
    GenresScreen,
    HeldScreen,
    IdleScreen,
    ListeningScreen,
    MostPlayedRow,
    MostPlayedScreen,
    OriginsScreen,
    TraceScreen,
    last_played_after,
    screen_for,
)
from now_spinning.notify.eink.screens.heading import draw_headings
from now_spinning.place import Place
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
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
from now_spinning.stats.origins import Origin, Stage
from now_spinning.stats.trace import TraceLine
from tests import fakes, goldens
from tests.paths import EXAMPLES


def test_screen_catalog_snapshots() -> None:
    stale = goldens.compare(_OUT_DIR, _rendered(_idle_screens()))

    assert not stale, (
        "screen goldens out of date — if intended, rerun with "
        "UPDATE_SNAPSHOTS=1:\n  " + "\n  ".join(stale)
    )


_OUT_DIR = EXAMPLES / "screens"


def _rendered(
    idle_screens: list[tuple[str, Drawable]],
) -> Iterator[tuple[str, Image]]:
    renderer = FrameRenderer(
        _W, _H, config=EinkConfig(), rng=cast("Random", _LongestVerb())
    )
    for label, screen in idle_screens:
        yield label, renderer.frame(screen).image
    for label, event, previous_event in _SCREENS:
        last_track_line = (
            None if previous_event is None else last_played_after(previous_event, None)
        )
        screen = screen_for(event, last_track_line)
        if isinstance(screen, HeldScreen):
            assert screen.fallback_screen is not None
            yield label, renderer.frame(screen.fallback_screen).image
            continue
        assert not isinstance(screen, IdleScreen)
        yield label, renderer.frame(screen).image


_W, _H = 960, 680


class _LongestVerb:
    """Stands in for the renderer's RNG: a fixed pick keeps the needle-down
    golden stable, and the longest verb is the widest label the screen holds."""

    def choice(self, options: Sequence[str]) -> str:
        return max(options, key=len)


_LONG_TITLE = ("Andante maestoso " * 27)[:450]


@pytest.mark.parametrize(
    "size", [(960, 680), (680, 960)], ids=["landscape", "portrait"]
)
@pytest.mark.parametrize(
    ("label", "titled"),
    [
        ("33__origins", {"title": _LONG_TITLE, "artist": _LONG_TITLE}),
        ("35__collection", {"subheading": _LONG_TITLE}),
        ("35a__collection__large", {"subheading": _LONG_TITLE}),
        (
            "37__most_played",
            {"rows": (MostPlayedRow(_LONG_TITLE, _LONG_TITLE, 1),) * 5},
        ),
        ("38__trace", {"heading": _LONG_TITLE, "subheading": _LONG_TITLE}),
    ],
)
def test_a_very_long_title_stays_off_the_foot_of_the_panel(
    label: str, titled: dict[str, Any], size: tuple[int, int]
) -> None:
    w, h = size
    screen = replace(dict(_idle_screens())[label], **titled)

    image = FrameRenderer(w, h, config=EinkConfig()).frame(screen).image

    foot = image.crop((0, round(h * 0.96), w, h))
    assert foot.getextrema() == (255, 255)


@pytest.mark.parametrize(
    "size", [(960, 680), (680, 960)], ids=["landscape", "portrait"]
)
def test_the_companies_stay_below_a_very_long_title_and_artist(
    size: tuple[int, int],
) -> None:
    w, h = size
    renderer = FrameRenderer(w, h, config=EinkConfig())
    screen = next(
        screen
        for label, screen in _idle_screens()
        if label.startswith("33d") and isinstance(screen, OriginsScreen)
    )
    titled = replace(screen, title=_LONG_TITLE, artist=_LONG_TITLE)

    headings_end = draw_headings(
        Typesetter(w, h), Draw(new_image("L", size)), _LONG_TITLE, _LONG_TITLE
    )

    image = renderer.frame(titled).image
    with_one_company = renderer.frame(replace(titled, origins=titled.origins[:1])).image

    headings = (0, 0, w, headings_end)
    assert image.crop(headings).tobytes() == with_one_company.crop(headings).tobytes()


def test_labels_are_unique() -> None:
    labels = [label for label, _, _ in _SCREENS]
    labels += [label for label, _ in _idle_screens()]

    assert len(set(labels)) == len(labels)


def _needle_dropped() -> PlaybackEvent:
    return PlaybackStarted(occurred_at=datetime.now(UTC))


def _identified(now_playing: NowPlayingSnapshot, **overrides: Any) -> PlaybackEvent:
    return TrackIdentified(
        occurred_at=datetime.now(UTC),
        now_playing=fakes.snapshot_with(now_playing, **overrides),
    )


def _side_ran_out() -> PlaybackEvent:
    return TrackEnded(occurred_at=datetime.now(UTC), side_ended=True)


def _unidentified() -> PlaybackEvent:
    return TrackStarted(occurred_at=datetime.now(UTC))


def _suggestion(artist: str, title: str, fact: str | None = None) -> PlaybackEnded:
    return fakes.ended_playback(
        datetime.now(UTC),
        RecordEnded(
            release=fakes.ENDED_RELEASE,
            side="B",
            suggestion=SuggestedRelease(
                release=ReleaseInfo(
                    discogs_id=1, artist=artist, title=title, cover_image=None
                ),
                shared=("Cool Jazz",),
            ),
            fact=None
            if fact is None
            else Fact(text=fact, shape="shape", group="group"),
        ),
    )


def _fact(text: str) -> PlaybackEnded:
    return fakes.ended_playback(
        datetime.now(UTC),
        SideEnded(
            release=fakes.ENDED_RELEASE,
            side="A",
            fact=Fact(text=text, shape="shape", group="group"),
        ),
    )


_TOPOGRAPHIC = "Tales from Topographic Oceans"
_CRIMSON = "King Crimson"
_COURT_RELEASE = "In the Court of the Crimson King (An Observation by King Crimson)"
_COURT_TRACK = (
    "The Court of the Crimson King (Including The Return of the Fire Witch "
    "and The Dance of the Puppets)"
)

_ILLINOIS = "Illinois"


def _now_playing(
    artist: str,
    release_title: str,
    position: str,
    index: int,
    title: str,
    duration_ms: int | None,
    *,
    next_track: TrackInfo | None = None,
    play_offset_ms: int = 0,
) -> NowPlayingSnapshot:
    return NowPlayingSnapshot(
        release=ReleaseInfo(
            discogs_id=1, artist=artist, title=release_title, cover_image=None
        ),
        track=TrackInfo(
            side=position[:1] if position[:1].isalpha() else "",
            position=position,
            index=index,
            title=title,
            duration_ms=duration_ms,
        ),
        play_offset_ms=play_offset_ms,
        fingerprint_id=None,
        title_similarity=None,
        next_track=next_track,
    )


_EVANS = "Bill Evans Trio"
_VANGUARD = "Sunday at the Village Vanguard"


def _next_track(position: str, index: int, title: str, duration_ms: int) -> TrackInfo:
    return TrackInfo(
        side=position[:1] if position[:1].isalpha() else "",
        position=position,
        index=index,
        title=title,
        duration_ms=duration_ms,
    )


_GLORIA = _now_playing(
    _EVANS,
    _VANGUARD,
    "A1",
    1,
    "Gloria's Step",
    376_000,
    play_offset_ms=90_000,
    next_track=_next_track("A2", 2, "My Man's Gone Now", 382_000),
)
_SOLAR = _now_playing(
    _EVANS, _VANGUARD, "A3", 3, "Solar", 536_000, play_offset_ms=200_000
)

_MOONCHILD = _now_playing(
    _CRIMSON,
    _COURT_RELEASE,
    "B1",
    4,
    "Moonchild (Including The Dream and The Illusion)",
    733_000,
    play_offset_ms=180_000,
    next_track=_next_track("B2", 5, _COURT_TRACK, 566_000),
)
_COURT = _now_playing(
    _CRIMSON,
    _COURT_RELEASE,
    "B2",
    5,
    _COURT_TRACK,
    566_000,
    play_offset_ms=240_000,
)

_MARY_TODD = _now_playing(
    "Sufjan Stevens",
    _ILLINOIS,
    "B1",
    6,
    "A Short Reprise for Mary Todd, Who Went Insane, but for Very Good Reasons",
    47_000,
    play_offset_ms=20_000,
    next_track=_next_track(
        "B2", 7, "Decatur, or, Round of Applause for Your Stepmother!", 187_000
    ),
)
_BLACK_HAWK = _now_playing(
    "Sufjan Stevens",
    _ILLINOIS,
    "A2",
    2,
    "The Black Hawk War, or, How to Demolish an Entire Civilization and Still "
    "Feel Good About Yourself in the Morning, or, We Apologize for the "
    "Inconvenience but You're Going to Have to Leave Now",
    135_000,
    play_offset_ms=60_000,
    next_track=_next_track("A3", 3, "Come On! Feel the Illinoise!", 366_000),
)

_FLY_ME = _now_playing(
    "Frank Sinatra with Count Basie and His Orchestra",
    "It Might as Well Be Swing",
    "A2",
    2,
    "Fly Me to the Moon (In Other Words)",
    150_000,
    play_offset_ms=45_000,
    next_track=_next_track("A3", 3, "I Wanna Be Around", 130_000),
)
_CHEEK = _now_playing(
    "Ella Fitzgerald and Louis Armstrong with the Oscar Peterson Quartet",
    "Ella and Louis",
    "B3",
    9,
    "Cheek to Cheek",
    352_000,
    play_offset_ms=100_000,
    next_track=_next_track("B4", 10, "The Nearness of You", 341_000),
)

_KARN_EVIL = _now_playing(
    "Emerson, Lake & Palmer",
    "Welcome Back My Friends to the Show That Never Ends — "
    "Ladies and Gentlemen, Emerson, Lake & Palmer",
    "A1",
    1,
    "Karn Evil 9: 1st Impression, Part 2",
    390_000,
    play_offset_ms=120_000,
)

_REVEALING = _now_playing(
    "Yes",
    _TOPOGRAPHIC,
    "A",
    1,
    "The Revealing Science of God (Dance of the Dawn)",
    1_227_000,
    play_offset_ms=400_000,
    next_track=_next_track("B", 2, "The Remembering (High the Memory)", 1_238_000),
)
_RITUAL = _now_playing(
    "Yes",
    _TOPOGRAPHIC,
    "D",
    4,
    "Ritual (Nous Sommes du Soleil)",
    1_295_000,
    play_offset_ms=500_000,
)

_FAST_AS_YOU_CAN = _now_playing(
    "Fiona Apple",
    "When the Pawn Hits the Conflicts He Thinks Like a King What He Knows "
    "Throws the Blows When He Goes to the Fight and He'll Win the Whole Thing "
    "'Fore He Enters the Ring There's No Body to Batter When Your Mind Is "
    "Your Might",
    "B2",
    7,
    "Fast as You Can",
    278_000,
    play_offset_ms=95_000,
    next_track=_next_track("B3", 8, "The Way Things Are", 265_000),
)

_AGUAS = _now_playing(
    "Elis Regina & Antônio Carlos Jobim",
    "Elis & Tom",
    "A1",
    1,
    "Águas de Março",
    215_000,
    play_offset_ms=75_000,
    next_track=_next_track("A2", 2, "Pois É", 168_000),
)

_SCREENS: list[tuple[str, PlaybackEvent, PlaybackEvent | None]] = [
    ("00__needle_down", _needle_dropped(), None),
    ("03__run_out", _side_ran_out(), _identified(_SOLAR)),
    ("04__run_out__no_last_track", _side_ran_out(), None),
    ("05__run_out__last_track_wraps", _side_ran_out(), _identified(_COURT)),
    ("06__run_out__last_track_elided", _side_ran_out(), _identified(_BLACK_HAWK)),
    ("07__playing__unidentified", _unidentified(), None),
    ("08__playing__unidentified_after_a_track", _unidentified(), _identified(_GLORIA)),
    (
        "09__suggestion",
        _suggestion("Chet Baker", "Chet Baker Sings"),
        _identified(_SOLAR),
    ),
    (
        "09a__suggestion__wraps",
        _suggestion(_CRIMSON, _COURT_RELEASE),
        _identified(_SOLAR),
    ),
    (
        "09b__suggestion__no_last_track",
        _suggestion("Sault", "Untitled (Black Is)"),
        None,
    ),
    (
        "09c__fact",
        _fact("Side B holds the longest track on the album, at 17:29"),
        _identified(_SOLAR),
    ),
    (
        "09d__fact__wraps",
        _fact(
            '"I Fall In Love Too Easily" is also on '
            'Chet Baker\'s "Chet Baker Sings Vol. 2"'
        ),
        _identified(_SOLAR),
    ),
    (
        "09e__fact__no_last_track",
        _fact("First released 4 years before anything else in the collection"),
        None,
    ),
    (
        "09f__fact__with_suggestion",
        _suggestion(
            "Chet Baker",
            "Chet Baker Sings",
            "First released in 1956, pressed in 2023",
        ),
        _identified(_SOLAR),
    ),
    ("10__playing__bar_empty", _identified(_GLORIA, play_offset_ms=0), None),
    ("11__playing__bar_full", _identified(_GLORIA, play_offset_ms=376_000), None),
    ("12__playing__bar_overrun", _identified(_GLORIA, play_offset_ms=999_000), None),
    ("13__playing__no_duration", _identified(_GLORIA, duration_ms=None), None),
    ("14__playing__no_next_track", _identified(_RITUAL), None),
    ("15__playing__next_track_on_other_side", _identified(_REVEALING), None),
    ("16__playing__next_track_steps_down", _identified(_MARY_TODD), None),
    ("17__playing__title_wraps", _identified(_MOONCHILD), None),
    ("18__playing__title_steps_down", _identified(_COURT), None),
    ("19__playing__title_elided", _identified(_BLACK_HAWK), None),
    ("20__playing__artist_steps_down", _identified(_FLY_ME), None),
    ("21__playing__artist_wraps", _identified(_CHEEK), None),
    ("22__playing__release_title_wraps", _identified(_KARN_EVIL), None),
    ("23__playing__release_title_elided", _identified(_FAST_AS_YOU_CAN), None),
    ("24__playing__no_artist", _identified(_GLORIA, artist=None), None),
    ("25__playing__no_release_title", _identified(_GLORIA, release_title=None), None),
    (
        "26__playing__no_artist_or_release_title",
        _identified(_GLORIA, artist=None, release_title=None),
        None,
    ),
    (
        "27__playing__no_side",
        _identified(
            _GLORIA,
            side="",
            track_position="1",
            track_index=1,
            next_track=_next_track("2", 2, "My Man's Gone Now", 382_000),
        ),
        None,
    ),
    ("28__playing__diacritics", _identified(_AGUAS), None),
]


def test_the_straining_releases_are_still_the_long_ones() -> None:
    assert len(_KARN_EVIL.release.title) > len(_COURT_RELEASE) > len(_VANGUARD)
    assert (
        len(_CHEEK.release.artist or "")
        > len(_FLY_ME.release.artist or "")
        > len(_EVANS)
    )
    assert len(_BLACK_HAWK.track.title) > len(_COURT.track.title)


def test_a_track_two_pressings_could_be_is_drawn_as_the_likeliest() -> None:
    settled = TrackIdentified(occurred_at=datetime.now(UTC), now_playing=_GLORIA)
    in_doubt = replace(settled, now_playing=replace(_GLORIA, settled=False))

    assert screen_for(in_doubt, None) == screen_for(settled, None)
    assert last_played_after(in_doubt, None) == last_played_after(settled, None)


def _idle_screens() -> list[tuple[str, Drawable]]:
    """Screens no event selects, built as the idle rotation builds them."""
    return [
        ("01__blank", BlankScreen()),
        ("30__listening", _listening(began_days_ago=900)),
        ("30a__listening__since_history_began", _listening(began_days_ago=75)),
        ("30b__listening__nothing_played", _listening(began_days_ago=900, played=())),
        (
            "32__distance",
            DistanceScreen(
                "17 miles of groove since August 9",
                "41,167 turns of the platter, far enough to reach Torrance!",
            ),
        ),
        (
            "32a__distance__wraps",
            DistanceScreen(
                "12,450 miles of groove since August 9, 2026",
                "30,286,754 turns of the platter, far enough to reach Santa Cruz de "
                "la Sierra, Bolivia!",
            ),
        ),
        (
            "32b__distance__nothing_played",
            DistanceScreen("Nothing spun since August 9", None),
        ),
        (
            "34__decades",
            DecadesScreen(
                "Mostly the 1950s in the past year",
                "Music from 1959 was heard most, for 14 h 20 min.",
                (
                    DecadeBar("1950s", 2460, "41 h"),
                    DecadeBar("1960s", 1080, "18 h"),
                    DecadeBar("1970s", 420, "7 h"),
                    DecadeBar("1980s", 0, ""),
                    DecadeBar("1990s", 35, "35 min"),
                    DecadeBar("2000s", 0, ""),
                    DecadeBar("2010s", 300, "5 h"),
                    DecadeBar("2020s", 780, "13 h"),
                ),
            ),
        ),
        (
            "34a__decades__one",
            DecadesScreen(
                "All the 1970s since October 1",
                "Music from 1975 was heard most, for 40 min.",
                (DecadeBar("1970s", 40, "40 min"),),
            ),
        ),
        (
            "38__trace",
            TraceScreen(
                "Moanin'",
                "Art Blakey & The Jazz Messengers. A line a track, rising with its "
                "level.",
                tuple(
                    TraceLine(_track_levels(seconds, seed), 0.0, 1.0)
                    for seed, seconds in enumerate(
                        (575, 420, 380, 300, 560, 410, 330, 450)
                    )
                ),
            ),
        ),
        (
            "38a__trace__partial",
            TraceScreen(
                "Moanin'",
                "Art Blakey & The Jazz Messengers. A line a track, rising with its "
                "level.",
                (
                    TraceLine(_track_levels(575, 0), 0.0, 1.0),
                    TraceLine(_track_levels(270, 1), 0.36, 1.0),
                    TraceLine(_track_levels(150, 2), 0.0, 0.39),
                    None,
                ),
            ),
        ),
        (
            "39__connections",
            ConnectionsScreen(
                "33 of 53 records share a credit with another",
                "Sterling Sound is credited on 10, drawn in black.",
                53,
                tuple(
                    Arc(start, end, shared=(start * 7 + end) % 3 + 1, marked=marked)
                    for start, end, marked in (
                        (0, 2, False),
                        (1, 5, False),
                        (2, 9, False),
                        (3, 4, False),
                        (5, 14, False),
                        (6, 8, False),
                        (9, 30, False),
                        (10, 12, False),
                        (14, 21, True),
                        (21, 24, True),
                        (24, 31, True),
                        (31, 33, True),
                        (33, 36, True),
                        (36, 40, True),
                        (15, 44, False),
                        (18, 26, False),
                        (27, 29, False),
                        (41, 47, False),
                        (44, 46, False),
                    )
                ),
                (
                    (0, "1950s"),
                    (5, "1960s"),
                    (14, "1970s"),
                    (21, "2000s"),
                    (30, "2010s"),
                    (40, "2020s"),
                ),
            ),
        ),
        (
            "40__genres",
            GenresScreen(
                "Jazz led 3 of 8 weeks since August 9",
                "Jazz 35%, Stage & Screen 19%, Funk / Soul 13% of the time listened.",
                date(2026, 8, 9),
                (
                    GenreBand("Other", (0, 20, 0, 39, 0, 35, 0, 0, 42, 0)),
                    GenreBand("Pop", (4, 0, 0, 30, 59, 0, 0, 27, 25, 0)),
                    GenreBand("Stage & Screen", (42, 20, 0, 0, 0, 178, 0, 0, 0, 0)),
                    GenreBand("Jazz", (41, 0, 0, 44, 90, 0, 0, 118, 69, 75)),
                    GenreBand("Funk / Soul", (4, 0, 0, 17, 100, 0, 0, 17, 25, 0)),
                    GenreBand("Hip Hop", (0, 0, 0, 0, 0, 0, 0, 0, 0, 139)),
                ),
            ),
        ),
        (
            "36__clock",
            ClockScreen(
                "Records go on mostly in the evening",
                "The busiest hour since August 9 was 8 to 9 pm, with 6 h 20 min.",
                (
                    (0, 0, 0, 0, 0, 0, 0, 0, 25, 40, 30, 0)
                    + (55, 20, 0, 35, 90, 140, 260, 330, 380, 240, 120, 45)
                ),
                20 * 60 + 17,
            ),
        ),
        (
            "37__most_played",
            MostPlayedScreen(
                "Most played in the last 30 days",
                "13 records, 27 plays",
                (
                    MostPlayedRow("Kind of Blue", "Miles Davis", 5),
                    MostPlayedRow("Chet Baker Sings", "Chet Baker", 4),
                    MostPlayedRow("Moanin'", "Art Blakey & The Jazz Messengers", 3),
                    MostPlayedRow(
                        'Symphony No. 9 in D Minor, Op. 125 "Choral"',
                        "Wiener Philharmoniker, Hans Schmidt-Isserstedt",
                        2,
                    ),
                    MostPlayedRow("Texas Soul", "Micah Edwards", 1),
                ),
            ),
        ),
        (
            "37a__most_played__one",
            MostPlayedScreen(
                "Most played in the last 30 days",
                "1 record, 1 play",
                (MostPlayedRow("Kind of Blue", "Miles Davis", 1),),
            ),
        ),
        (
            "37b__most_played__compilation",
            MostPlayedScreen(
                "Most played in the last 30 days",
                "2 records, 5 plays",
                (
                    MostPlayedRow("Saturday Night Fever", None, 3),
                    MostPlayedRow("Kind of Blue", "Miles Davis", 2),
                ),
            ),
        ),
        (
            "35__collection",
            CollectionScreen(
                "18 of 53 records played since August 9",
                "Kind of Blue was played most, 6 times.",
                (6, 5, 4, 4, 3, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1) + (0,) * 35,
            ),
        ),
        (
            "35a__collection__large",
            CollectionScreen(
                "212 of 480 records played in the past year",
                "4 records were played most, 9 times each.",
                tuple(
                    sorted(((at * 7919) % 11 % 6 for at in range(480)), reverse=True)
                ),
            ),
        ),
        (
            "33__origins",
            OriginsScreen(
                "Kind of Blue",
                "Miles Davis",
                (
                    Origin(
                        "Columbia 30th Street Studio", (Stage.RECORDED,), _MANHATTAN
                    ),
                    Origin("Cohearent Audio", (Stage.CUT,), _LOS_ANGELES),
                    Origin(
                        "Record Technology Incorporated", (Stage.PLATED,), _CAMARILLO
                    ),
                ),
                _NEW_YORK,
            ),
        ),
        (
            "33b__origins__compilation",
            OriginsScreen(
                "Saturday Night Fever",
                None,
                (
                    Origin("Criteria Studios", (Stage.RECORDED,), Place(25.89, -80.17)),
                    Origin(
                        "Record Technology Incorporated", (Stage.PLATED,), _CAMARILLO
                    ),
                ),
                _NEW_YORK,
            ),
        ),
        (
            "33a__origins__crowded",
            OriginsScreen(
                "Band on the Run",
                "Paul McCartney & Wings",
                (
                    Origin("EMI Studios Lagos", (Stage.RECORDED,), Place(6.443, 3.376)),
                    Origin("Record Plant", (Stage.MIXED,), Place(34.09, -118.343)),
                    Origin(
                        "Capitol Mastering",
                        (Stage.MASTERED, Stage.CUT),
                        Place(34.098, -118.33),
                    ),
                    Origin(
                        "Capitol Records Pressing Plant, Los Angeles",
                        (Stage.PRESSED,),
                        Place(34.095, -118.231),
                    ),
                ),
                None,
            ),
        ),
        (
            "33b__origins__every_stage",
            OriginsScreen(
                "Welcome Interstate Managers",
                "Fountains of Wayne",
                (
                    Origin("Sawmills Studio", (Stage.RECORDED,), Place(50.417, -4.75)),
                    Origin("A&R Studios", (Stage.MIXED,), _MANHATTAN),
                    Origin(
                        "Metropolis Mastering", (Stage.MASTERED,), Place(51.493, -0.25)
                    ),
                    Origin("Well Made Music", (Stage.CUT,), Place(36.596, -82.189)),
                    Origin("Customatrix", (Stage.PLATED,), Place(34.25, -118.6)),
                    Origin("United Record Pressing", (Stage.PRESSED,), _NASHVILLE),
                    Origin(
                        "Stoughton Printing Co.",
                        (Stage.PRINTED,),
                        Place(34.03, -117.93),
                    ),
                ),
                _NEW_YORK,
            ),
        ),
        (
            "33c__origins__across_the_pacific",
            OriginsScreen(
                "Kind of Blue",
                "Miles Davis",
                (
                    Origin("Cohearent Audio", (Stage.CUT,), _LOS_ANGELES),
                    Origin("Toyo Kasei", (Stage.PRESSED,), Place(35.36, 139.39)),
                ),
                Place(-33.87, 151.21),
            ),
        ),
        (
            "33d__origins__no_room_for_the_map",
            OriginsScreen(
                'Symphony No. 9 in D Minor, Op. 125 "Choral": IV. Presto, '
                "Allegro assai, Allegro molto, Andante maestoso, Adagio ma non "
                "troppo, ma divoto, Allegro energico, sempre ben marcato",
                "Wiener Philharmoniker, Hans Schmidt-Isserstedt, Joan Sutherland",
                tuple(
                    Origin(name, (stage,), _NASHVILLE)
                    for name, stage in (
                        ("Sofiensaal of the Vienna Philharmonic", Stage.RECORDED),
                        ("Decca Studios West Hampstead London", Stage.MIXED),
                        ("The Mastering Lab of Hollywood California", Stage.MASTERED),
                        ("Abbey Road Studios Lacquer Room Number Two", Stage.CUT),
                        ("Europadisc Plating Facility of Long Island", Stage.PLATED),
                        ("Record Technology Incorporated of Camarillo", Stage.PRESSED),
                        (
                            "Stoughton Printing Company of the City of Industry",
                            Stage.PRINTED,
                        ),
                    )
                ),
                _NEW_YORK,
            ),
        ),
    ]


_NEW_YORK = Place(40.7128, -74.006)
_NASHVILLE = Place(36.1425, -86.7714)
_CAMARILLO = Place(34.2078, -119.0361)
_MANHATTAN = Place(40.7615, -73.9877)
_LOS_ANGELES = Place(34.246, -118.486)


_AT = datetime(2026, 10, 10, 22, 41, tzinfo=UTC)
"""A Saturday night."""


def _listening(
    *,
    began_days_ago: int,
    played: tuple[int, ...] = (0, 0, 25, 0, 50, 0, 0, 100, 0, 200, 30),
) -> ListeningScreen:
    """A week of listening repeated through the year, in minutes a day."""
    listens = tuple(
        fakes.listen_line(_AT - timedelta(days=day), minutes=minutes)
        for day in range(began_days_ago)
        if played and (minutes := played[day % len(played)])
    )
    history = History(began_at=_AT - timedelta(days=began_days_ago), listens=listens)
    screen = listening_screen(history, _AT, UTC)
    assert screen is not None
    return screen


def _track_levels(seconds: int, seed: int) -> tuple[float, ...]:
    """A track's level wandering about its middle, smoothed over a few
    seconds, the same on every run."""
    rng = Random(seed)
    level, levels = 0.7, list[float]()
    for _ in range(seconds):
        level = min(1.0, max(0.35, level + rng.uniform(-0.06, 0.06)))
        levels.append(level)
    return tuple(
        round(
            sum(levels[max(0, at - 3) : at + 4]) / len(levels[max(0, at - 3) : at + 4]),
            3,
        )
        for at in range(seconds)
    )
