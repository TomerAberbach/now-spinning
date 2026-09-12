"""Image snapshot tests for e-ink screens no recorded session produces.

``tests/notify/eink/test_eink_snapshots.py`` covers what the panel shows on a normal
session, so it only ever renders what those sessions happened to contain: an
identified track, a wrapping-but-not-truncating title, a next track on the same
side. The edge cases — identification never landing, a title too long for the
panel, an empty or full progress bar, a missing artist — never appear there.

This collection renders them from hand-built events into ``examples/screens/``,
where they can be browsed alongside the session goldens and reviewed in a diff
when the layout changes. Same mechanics as the session snapshots: the first run
writes the goldens, ``UPDATE_SNAPSHOTS=1`` rewrites and prunes them.

Every screen uses a real release — a genuine artist, album, tracklist position
and running time. Records that actually strain the layout exist, so inventing
one would only prove the layout survives text nobody will ever play.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from random import Random
from typing import Any, cast

import pytest

pytest.importorskip("PIL")

from PIL.Image import Image

from now_spinning.analyze.turntable import TurntableState
from now_spinning.config import EinkConfig
from now_spinning.notify.eink.render import Renderer
from now_spinning.notify.eink.screen import (
    Held,
    LastPlayed,
    last_played,
    screen_for,
)
from now_spinning.playback import (
    Fact,
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    RecordEnded,
    ReleaseInfo,
    SideEnded,
    Suggested,
    TrackEnded,
    TrackIdentified,
    TrackInfo,
    TrackStarted,
)
from tests import fakes, goldens
from tests.paths import EXAMPLES

_W, _H = 960, 680


def last_played_of(event: PlaybackEvent | None) -> LastPlayed | None:
    """What a screen following ``event`` would name as last played."""
    if not isinstance(event, TrackIdentified):
        return None
    return last_played(event.now_playing)


_OUT_DIR = EXAMPLES / "screens"


def _track(
    artist: str,
    album: str,
    position: str,
    index: int,
    title: str,
    duration_ms: int | None,
    *,
    next_track: TrackInfo | None = None,
    play_offset_ms: int = 0,
) -> NowPlayingSnapshot:
    return NowPlayingSnapshot(
        release=ReleaseInfo(discogs_id=1, artist=artist, title=album, cover_image=None),
        track=TrackInfo(
            side=position[:1] if position[:1].isalpha() else "",
            position=position,
            index=index,
            title=title,
            duration_ms=duration_ms,
        ),
        play_offset_ms=play_offset_ms,
        fingerprint_id=None,
        match_similarity=None,
        next_track=next_track,
    )


def _up_next(position: str, index: int, title: str, duration_ms: int) -> TrackInfo:
    return TrackInfo(
        side=position[:1] if position[:1].isalpha() else "",
        position=position,
        index=index,
        title=title,
        duration_ms=duration_ms,
    )


# Bill Evans Trio — Sunday at the Village Vanguard (Riverside, 1961). The
# ordinary case: short title, short artist, a next track on the same side.
_EVANS = "Bill Evans Trio"
_VANGUARD = "Sunday at the Village Vanguard"
_GLORIA = _track(
    _EVANS,
    _VANGUARD,
    "A1",
    1,
    "Gloria's Step",
    376_000,
    play_offset_ms=90_000,
    next_track=_up_next("A2", 2, "My Man's Gone Now", 382_000),
)
# A3 "Solar" closes the side, so nothing follows it before the flip.
_SOLAR = _track(_EVANS, _VANGUARD, "A3", 3, "Solar", 536_000, play_offset_ms=200_000)

# King Crimson — In the Court of the Crimson King (Island, 1969). Both the
# album and its track titles carry parenthetical subtitles, which is what makes
# them long enough to wrap and to walk down the size scale.
_CRIMSON = "King Crimson"
_COURT_LP = "In the Court of the Crimson King (An Observation by King Crimson)"
_COURT_TRACK = (
    "The Court of the Crimson King (Including The Return of the Fire Witch "
    "and The Dance of the Puppets)"
)
_MOONCHILD = _track(
    _CRIMSON,
    _COURT_LP,
    "B1",
    4,
    "Moonchild (Including The Dream and The Illusion)",
    733_000,
    play_offset_ms=180_000,
    next_track=_up_next("B2", 5, _COURT_TRACK, 566_000),
)
_COURT = _track(
    _CRIMSON,
    _COURT_LP,
    "B2",
    5,
    _COURT_TRACK,
    566_000,
    play_offset_ms=240_000,
)

# Sufjan Stevens — Illinois (Asthmatic Kitty, 2005), whose track titles run
# long enough to strain every line on the card. Two consecutive ones, where
# what follows needs a smaller size but still fits its row…
_ILLINOIS = "Illinois"
_MARY_TODD = _track(
    "Sufjan Stevens",
    _ILLINOIS,
    "B1",
    6,
    "A Short Reprise for Mary Todd, Who Went Insane, but for Very Good Reasons",
    47_000,
    play_offset_ms=20_000,
    next_track=_up_next(
        "B2", 7, "Decatur, or, Round of Applause for Your Stepmother!", 187_000
    ),
)
# …and one no readable size holds whole.
_BLACK_HAWK = _track(
    "Sufjan Stevens",
    _ILLINOIS,
    "A2",
    2,
    "The Black Hawk War, or, How to Demolish an Entire Civilization and Still "
    "Feel Good About Yourself in the Morning, or, We Apologize for the "
    "Inconvenience but You're Going to Have to Leave Now",
    135_000,
    play_offset_ms=60_000,
    next_track=_up_next("A3", 3, "Come On! Feel the Illinoise!", 366_000),
)

# A billed backing band runs the artist line long. Frank Sinatra with Count
# Basie and His Orchestra — It Might as Well Be Swing (Reprise, 1964) still
# fits one line once it steps down the scale…
_FLY_ME = _track(
    "Frank Sinatra with Count Basie and His Orchestra",
    "It Might as Well Be Swing",
    "A2",
    2,
    "Fly Me to the Moon (In Other Words)",
    150_000,
    play_offset_ms=45_000,
    next_track=_up_next("A3", 3, "I Wanna Be Around", 130_000),
)
# …while Ella and Louis' backing quartet takes the credit past what the smallest
# size holds, so it wraps instead. Ella and Louis (Verve, 1956).
_CHEEK = _track(
    "Ella Fitzgerald and Louis Armstrong with the Oscar Peterson Quartet",
    "Ella and Louis",
    "B3",
    9,
    "Cheek to Cheek",
    352_000,
    play_offset_ms=100_000,
    next_track=_up_next("B4", 10, "The Nearness of You", 341_000),
)

# Emerson, Lake & Palmer — Welcome Back My Friends… (Manticore, 1974). The
# album title is a sentence, and wraps where the artist does not.
_KARN_EVIL = _track(
    "Emerson, Lake & Palmer",
    "Welcome Back My Friends to the Show That Never Ends — "
    "Ladies and Gentlemen, Emerson, Lake & Palmer",
    "A1",
    1,
    "Karn Evil 9: 1st Impression, Part 2",
    390_000,
    play_offset_ms=120_000,
)

# Yes — Tales from Topographic Oceans (Atlantic, 1973): one track per side, so
# what follows is always across the flip, and side D has nothing after it.
_TOPOGRAPHIC = "Tales from Topographic Oceans"
_REVEALING = _track(
    "Yes",
    _TOPOGRAPHIC,
    "A",
    1,
    "The Revealing Science of God (Dance of the Dawn)",
    1_227_000,
    play_offset_ms=400_000,
    next_track=_up_next("B", 2, "The Remembering (High the Memory)", 1_238_000),
)
_RITUAL = _track(
    "Yes",
    _TOPOGRAPHIC,
    "D",
    4,
    "Ritual (Nous Sommes du Soleil)",
    1_295_000,
    play_offset_ms=500_000,
)

# Fiona Apple's second album is titled with the whole of a 90-word poem
# (Epic, 1999), which no pair of lines can hold at any size.
_FAST_AS_YOU_CAN = _track(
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
    next_track=_up_next("B3", 8, "The Way Things Are", 265_000),
)

# Elis Regina & Antônio Carlos Jobim — Elis & Tom (Philips, 1974).
_AGUAS = _track(
    "Elis Regina & Antônio Carlos Jobim",
    "Elis & Tom",
    "A1",
    1,
    "Águas de Março",
    215_000,
    play_offset_ms=75_000,
    next_track=_up_next("A2", 2, "Pois É", 168_000),
)


class _LongestVerb:
    """Stands in for the renderer's RNG so the needle-down golden is stable —
    and shows the widest label the screen has to hold."""

    def choice(self, options: Sequence[str]) -> str:
        return max(options, key=len)


def _playing(track: NowPlayingSnapshot, **overrides: Any) -> PlaybackEvent:
    return TrackIdentified(
        occurred_at=datetime.now(UTC),
        now_playing=fakes.snapshot_with(track, **overrides),
    )


def _status(
    state: TurntableState, previous: PlaybackEvent | None = None
) -> tuple[PlaybackEvent, PlaybackEvent | None]:
    at = datetime.now(UTC)
    event = {
        TurntableState.NEEDLE_DOWN: PlaybackStarted(occurred_at=at),
        TurntableState.RUN_OUT_GROOVE: TrackEnded(occurred_at=at, side_ended=True),
        TurntableState.IDLE: PlaybackEnded(occurred_at=at),
        TurntableState.STOPPED: PlaybackEnded(occurred_at=at),
        TurntableState.PLAYING: TrackStarted(occurred_at=at),
    }[state]
    return event, previous


def _play_next(artist: str, title: str, fact: str | None = None) -> PlaybackEnded:
    """A record finishing, with what the ranking said to put on next."""
    return PlaybackEnded(
        occurred_at=datetime.now(UTC),
        ending=RecordEnded(
            play_next=Suggested(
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
    """A side ending with something to say and nothing to put on next.

    The ordinary case mid-record: the needle is up, someone is about to
    flip, and no record has finished for a suggestion to follow.
    """
    return PlaybackEnded(
        occurred_at=datetime.now(UTC),
        ending=SideEnded(fact=Fact(text=text, shape="shape", group="group")),
    )


# (label, event, previous event). The previous event only ever supplies the
# "LAST <track>" line on a status screen.
_SCREENS: list[tuple[str, PlaybackEvent, PlaybackEvent | None]] = [
    # -- status screens, with and without a track to look back on ------------
    ("00__needle_down", *_status(TurntableState.NEEDLE_DOWN)),
    ("01__idle__blank", *_status(TurntableState.IDLE, _playing(_GLORIA))),
    ("02__stopped__blank", *_status(TurntableState.STOPPED, _playing(_GLORIA))),
    ("03__run_out_groove", *_status(TurntableState.RUN_OUT_GROOVE, _playing(_SOLAR))),
    # Nothing identified all side, so there is no track to name.
    ("04__run_out_groove__no_last_track", *_status(TurntableState.RUN_OUT_GROOVE)),
    (
        "05__run_out_groove__last_track_wraps",
        *_status(TurntableState.RUN_OUT_GROOVE, _playing(_COURT)),
    ),
    # Past what the line cap holds, so the rest of the track is elided.
    (
        "06__run_out_groove__last_track_elided",
        *_status(TurntableState.RUN_OUT_GROOVE, _playing(_BLACK_HAWK)),
    ),
    # Identification never landed: the playing card has no track to draw, so
    # the status screen stands in for it.
    ("07__playing__unidentified", *_status(TurntableState.PLAYING)),
    (
        "08__playing__unidentified_after_a_track",
        *_status(TurntableState.PLAYING, _playing(_GLORIA)),
    ),
    # -- the end of a record, which names what to play next ------------------
    ("09__play_next", _play_next("Chet Baker", "Chet Baker Sings"), _playing(_SOLAR)),
    # A record whose artist and title together outrun the line.
    ("09a__play_next__wraps", _play_next(_CRIMSON, _COURT_LP), _playing(_SOLAR)),
    # Nothing was identified all side, so only the suggestion is named.
    ("09b__play_next__no_last_track", _play_next("Sault", "Untitled (Black Is)"), None),
    # -- a side ending with something to say ---------------------------------
    (
        "09c__fact",
        _fact("Side B holds the longest track on the record, at 17:29"),
        _playing(_SOLAR),
    ),
    # A sentence long enough to take two lines under the tagged one.
    (
        "09d__fact__wraps",
        _fact(
            '"I Fall In Love Too Easily" is also on '
            'Chet Baker\'s "Chet Baker Sings Vol. 2"'
        ),
        _playing(_SOLAR),
    ),
    # Nothing identified the side, so the fact stands on its own.
    ("09e__fact__no_last_track", _fact("The oldest recording on the shelf"), None),
    # A finished record: what to put on next, and a fact under it.
    (
        "09f__fact__with_play_next",
        _play_next(
            "Chet Baker",
            "Chet Baker Sings",
            "Recorded in 1956, pressed in 2023",
        ),
        _playing(_SOLAR),
    ),
    # -- playing card ---------------------------------------------------------
    ("10__playing__bar_empty", _playing(_GLORIA, play_offset_ms=0), None),
    ("11__playing__bar_full", _playing(_GLORIA, play_offset_ms=376_000), None),
    # Past the end (the local playhead overran the track): the bar clamps.
    ("12__playing__bar_overrun", _playing(_GLORIA, play_offset_ms=999_000), None),
    # Discogs lists no running time for this track, so there is no bar at all.
    ("13__playing__no_duration", _playing(_GLORIA, duration_ms=None), None),
    # Side D of a four-side set: nothing follows it.
    ("14__playing__no_next_track", _playing(_RITUAL), None),
    # A next track on the far side isn't up next — someone has to flip first,
    # so the row says the side is ending instead.
    ("15__playing__next_track_on_other_side", _playing(_REVEALING), None),
    # The up-next row never wraps, so it steps down its scale and then elides.
    ("16__playing__next_track_steps_down", _playing(_MARY_TODD), None),
    # This one wraps the title and elides the next track at once.
    ("17__playing__title_wraps", _playing(_MOONCHILD), None),
    # Long enough to need the bottom of the size scale, but still whole.
    ("18__playing__title_steps_down", _playing(_COURT), None),
    # Past what the smallest size holds — the title's own elision.
    ("19__playing__title_elided", _playing(_BLACK_HAWK), None),
    # A billed backing band, at the two lengths the artist line handles
    # differently: one stepped down to fit, one too long for any size.
    ("20__playing__artist_steps_down", _playing(_FLY_ME), None),
    ("21__playing__artist_wraps", _playing(_CHEEK), None),
    ("22__playing__album_wraps", _playing(_KARN_EVIL), None),
    # Past two lines at the smallest size, the last one is elided.
    ("23__playing__album_elided", _playing(_FAST_AS_YOU_CAN), None),
    # One of the pair missing, then the other: the gap above whichever line
    # survives comes from the title, not from its absent partner.
    ("24__playing__no_artist", _playing(_GLORIA, artist=None), None),
    ("25__playing__no_album", _playing(_GLORIA, release_title=None), None),
    # Neither reached the tracklist, so the title stands alone.
    (
        "26__playing__no_artist_or_album",
        _playing(_GLORIA, artist=None, release_title=None),
        None,
    ),
    # Some Discogs entries number a tracklist straight through rather than by
    # side. ``parse_side`` yields "" for those, so the header has no letter.
    (
        "27__playing__no_side",
        _playing(
            _GLORIA,
            side="",
            track_position="1",
            track_index=1,
            next_track=_up_next("2", 2, "My Man's Gone Now", 382_000),
        ),
        None,
    ),
    ("28__playing__diacritics", _playing(_AGUAS), None),
]


def _rendered() -> Iterator[tuple[str, Image]]:
    renderer = Renderer(_W, _H, config=EinkConfig(), rng=cast("Random", _LongestVerb()))
    for label, event, previous in _SCREENS:
        screen = screen_for(event, last_played_of(previous))
        # A playing event with nothing identified holds the panel, carrying the
        # screen the sink falls back on once it gives up waiting. That fallback
        # is what the two "unidentified" entries below collection.
        if isinstance(screen, Held):
            assert screen.fallback is not None
            yield label, renderer.frame(screen.fallback).image
            continue
        yield label, renderer.frame(screen).image


def test_screen_catalog_snapshots() -> None:
    stale = goldens.compare(_OUT_DIR, _rendered())

    assert not stale, (
        "screen goldens out of date — if intended, rerun with "
        "UPDATE_SNAPSHOTS=1:\n  " + "\n  ".join(stale)
    )


def test_labels_are_unique() -> None:
    labels = [label for label, _, _ in _SCREENS]

    assert len(set(labels)) == len(labels)  # else one golden overwrites another


def test_the_straining_releases_are_still_the_long_ones() -> None:
    # Each case is named for the strain it puts on the layout; a release swapped
    # for a shorter one would leave the name describing a screen it no longer is.
    assert len(_KARN_EVIL.release.title) > len(_COURT_LP) > len(_VANGUARD)
    assert len(_CHEEK.release.artist) > len(_FLY_ME.release.artist) > len(_EVANS)
    assert len(_BLACK_HAWK.track.title) > len(_COURT.track.title)
