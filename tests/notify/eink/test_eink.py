import asyncio
import random
import sys
import threading
import time
import types
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from enum import IntEnum, auto
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from PIL import Image as ImageModule
from PIL.Image import Image
from PIL.ImageDraw import ImageDraw

from now_spinning import journal
from now_spinning.config import EinkConfig
from now_spinning.control import (
    ScreenQueued,
    ScreenRefused,
    ScreenReply,
    ScreenShown,
    ScreenUnqueued,
)
from now_spinning.history import HistoryReader
from now_spinning.history.lines import write_listen, write_playback
from now_spinning.idle_slot import IdleSlot
from now_spinning.journal.reader import read
from now_spinning.live_state import PanelStatus
from now_spinning.notify.eink.draw.typeset import (
    MONO,
    MONO_BOLD,
    SERIF_DISPLAY,
    SERIF_TEXT,
    Typesetter,
)
from now_spinning.notify.eink.idle import IdleScreens, UndrawableScreen
from now_spinning.notify.eink.panel import (
    ChipSelectStillParked,
    Panel,
    RotatedPanel,
    Strip,
    WavesharePanel,
    shades_of,
)
from now_spinning.notify.eink.render import Frame, FrameRenderer
from now_spinning.notify.eink.schedule import RefreshPolicy, bar_interval_s
from now_spinning.notify.eink.screen import (
    BlankScreen,
    CardScreen,
    DistanceScreen,
    Drawable,
    HeldScreen,
    IdleDrawable,
    IdleScreen,
    LastTrackLine,
    ListeningScreen,
    ReleaseLine,
    Screen,
    StatusKind,
    StatusScreen,
    bar,
    last_played_after,
    screen_for,
)
from now_spinning.notify.eink.screens import card, status
from now_spinning.notify.eink.screens.card import (
    ARTIST_SIZES,
    ARTIST_TRACKING,
    NEXT_SIZES,
    PAIR_MAX_LINES,
    RELEASE_TITLE_SIZES,
    TITLE_SIZES,
)
from now_spinning.notify.eink.screens.status import (
    HEADLINE_SIZE,
    LAST_TAG,
    NEEDLE_DOWN_VERBS,
    TAG_GAP_STEP,
    TAG_SIZE,
    TAG_TRACKING,
    TAGGED_MAX_LINES,
    TEXT_SIZE,
)
from now_spinning.notify.eink.sink import EinkSink, PanelUnavailable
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
from tests import fakes

pytest.importorskip("PIL")

POLICY = RefreshPolicy(min_progress_refresh_s=EinkConfig().min_progress_refresh_s)

NEXT_TRACK = TrackInfo(
    side="A", position="A3", index=3, title="My Man's Gone Now", duration_ms=380_000
)
NOW_PLAYING = NowPlayingSnapshot(
    release=ReleaseInfo(
        discogs_id=1,
        artist="Bill Evans",
        title="Sunday at the Village Vanguard",
        cover_image=None,
    ),
    track=TrackInfo(
        side="A", position="A2", index=2, title="Gloria's Step", duration_ms=360_000
    ),
    play_offset_ms=90_000,
    fingerprint_id=None,
    title_similarity=None,
    next_track=NEXT_TRACK,
)


@pytest.mark.parametrize(
    "grayscale,mode,ink", [(True, "L", (0, 255)), (False, "1", (0, 1))]
)
def test_a_card_frame_is_panel_sized_with_a_full_width_strip(
    grayscale: bool, mode: str, ink: tuple[int, int]
) -> None:
    config = EinkConfig(grayscale=grayscale)
    frame = FrameRenderer(480, 320, config=config).frame(card_screen())

    assert frame.image.mode == mode
    assert frame.image.size == (480, 320)
    assert frame.image.getextrema() == ink
    assert progress_strip(frame).crop(480) == (
        0,
        progress_strip(frame).top,
        480,
        progress_strip(frame).bottom,
    )


def test_a_grayscale_frame_is_antialiased_everywhere_but_the_progress_strip() -> None:
    frame = FrameRenderer(960, 680, config=EinkConfig()).frame(card_screen())
    shades = shades_of(frame.image)
    strip = progress_strip(frame)

    assert set(np.unique(shades[strip.top : strip.bottom]).tolist()) <= {0, 3}
    assert set(np.unique(shades).tolist()) == {0, 1, 2, 3}


def test_the_running_time_sits_clear_of_the_strip_so_it_keeps_its_antialiasing() -> (
    None
):
    render = FrameRenderer(960, 680, config=EinkConfig()).frame
    # The same fraction on both, so the bar is drawn alike and only the numeral
    # differs between the two frames.
    a = render(card_screen(play_offset_ms=91_000, duration_ms=182_000))
    b = render(card_screen(play_offset_ms=301_000, duration_ms=602_000))
    changed = np.where((np.asarray(a.image) != np.asarray(b.image)).any(axis=1))[0]
    y0 = progress_strip(a).top

    assert len(changed) > 0
    assert changed.max() < y0, "the running time reaches into the refresh strip"
    numeral = shades_of(a.image)[changed.min() : changed.max() + 1]
    assert {1, 2} & set(np.unique(numeral).tolist())


def test_the_strip_holds_the_bar_and_nothing_else() -> None:
    frame = FrameRenderer(960, 680, config=EinkConfig()).frame(card_screen())
    rows = progress_strip(frame)
    strip = np.asarray(frame.image)[rows.top : rows.bottom]
    margin = Typesetter(960, 680).margin

    inked = np.where((strip == 0).any(axis=1))[0]
    assert len(inked) > 0
    for row in inked:
        assert np.where(strip[row] == 0)[0].min() == margin


def progress_strip(frame: Frame) -> Strip:
    assert frame.strip is not None
    return frame.strip


@pytest.mark.parametrize("grayscale,shades", [(True, {0, 1, 2, 3}), (False, {0, 3})])
def test_an_icon_is_as_smooth_as_the_type_beside_it(
    grayscale: bool, shades: set[int]
) -> None:
    config = EinkConfig(grayscale=grayscale)
    image = FrameRenderer(960, 680, config=config).frame(card_screen()).image
    icon = shades_of(image.crop((820, 40, 940, 160)))

    assert set(np.unique(icon).tolist()) == shades


@pytest.mark.parametrize(
    "field", ["track_title", "artist", "release_title", "next_track"]
)
def test_no_field_can_overrun_the_margin(field: str) -> None:
    long = "Nick Cave and the Bad Seeds featuring the London Session Orchestra"
    next_track = replace(NEXT_TRACK, title=long)
    image = (
        FrameRenderer(960, 680, config=EinkConfig())
        .frame(card_screen(**{field: long if field != "next_track" else next_track}))
        .image
    )

    inked = np.where((np.asarray(image.convert("L")) == 0).any(axis=0))[0]
    margin = Typesetter(960, 680).margin
    assert inked.max() <= image.width - margin


_LABELLED = set(StatusKind) - {StatusKind.NEEDLE_DOWN}

_LAST_TRACK_LINE = LastTrackLine("A2", "Gloria's Step", "Bill Evans")


@pytest.mark.parametrize("kind", sorted(StatusKind))
def test_status_screens_render_without_a_strip(kind: StatusKind) -> None:
    frame = FrameRenderer(480, 320, config=EinkConfig()).frame(
        StatusScreen(kind, _LAST_TRACK_LINE)
    )

    assert frame.image.size == (480, 320)
    assert frame.image.getextrema() == (0, 255)
    assert frame.strip is None


@pytest.mark.parametrize("kind", sorted(_LABELLED))
def test_every_status_headline_is_prose_not_a_state_name(kind: StatusKind) -> None:
    label = status.headline(kind, random.Random())

    assert label != kind.value
    assert label[0].isupper()


@pytest.mark.parametrize(
    "name,sizes,tracking",
    [
        (MONO_BOLD, ARTIST_SIZES, ARTIST_TRACKING),
        (SERIF_TEXT, RELEASE_TITLE_SIZES, 0.0),
        (SERIF_TEXT, NEXT_SIZES, 0.0),
    ],
    ids=["artist", "release title", "up-next"],
)
def test_a_line_steps_down_its_scale_before_being_elided(
    name: str, sizes: tuple[float, ...], tracking: float
) -> None:
    typesetter = Typesetter(960, 680)
    max_w = 960 - 2 * typesetter.margin
    text = "Wordsworth " * 2
    while typesetter.measure(text, typesetter.font(name, sizes[0]), 0) <= max_w:
        text += "Wordsworth "

    lines, font, spacing = typesetter.fit_line(text, name, sizes, max_w, tracking)

    assert lines == [text.strip()]
    assert font.size < round(680 * sizes[0])
    assert typesetter.measure(lines[0], font, spacing) <= max_w


def test_a_pair_line_wraps_only_once_the_whole_scale_has_been_tried() -> None:
    typesetter = Typesetter(960, 680)
    artist = "NICK CAVE AND THE BAD SEEDS FEATURING THE LONDON SESSION ORCHESTRA"

    lines, font, spacing = typesetter.fit_line(
        artist, MONO_BOLD, ARTIST_SIZES, 818, ARTIST_TRACKING, PAIR_MAX_LINES
    )

    assert " ".join(lines) == artist
    assert len(lines) == 2
    assert font.size == round(680 * max(ARTIST_SIZES))
    assert max(typesetter.measure(line, font, spacing) for line in lines) <= 818


def test_a_pair_line_past_the_last_line_and_size_is_still_elided() -> None:
    typesetter = Typesetter(960, 680)
    release_title = " ".join(["Whatever People Say I Am That's What I'm Not"] * 4)

    lines, font, _ = typesetter.fit_line(
        release_title,
        SERIF_TEXT,
        RELEASE_TITLE_SIZES,
        818,
        max_lines=PAIR_MAX_LINES,
    )

    assert len(lines) == PAIR_MAX_LINES
    assert lines[-1].endswith("…")
    assert font.size == round(680 * min(RELEASE_TITLE_SIZES))


@pytest.mark.parametrize("max_lines", [1, PAIR_MAX_LINES])
def test_a_word_too_long_for_any_size_is_elided_to_the_width(max_lines: int) -> None:
    typesetter = Typesetter(960, 680)
    word = "A" * 60

    lines, font, spacing = typesetter.fit_line(
        word, MONO_BOLD, ARTIST_SIZES, 800, ARTIST_TRACKING, max_lines
    )

    assert len(lines) == 1
    assert lines[0].startswith("AAA") and lines[0].endswith("…")
    assert typesetter.measure(lines[0], font, spacing) <= 800


def test_a_title_word_too_long_for_any_size_is_elided_to_the_width() -> None:
    typesetter = Typesetter(960, 680)

    lines, font = typesetter.fit_title(
        "Supercalifragilistic" * 4, SERIF_DISPLAY, TITLE_SIZES, 800, 400
    )

    assert max(typesetter.measure(line, font, 0) for line in lines) <= 800


def test_the_next_track_row_never_wraps() -> None:
    typesetter = Typesetter(960, 680)
    long = " ".join(["Whatever People Say I Am That's What I'm Not"] * 4)

    lines, _, _ = typesetter.fit_line(long, SERIF_TEXT, NEXT_SIZES, 668)

    assert len(lines) == 1


def test_letter_spacing_shrinks_with_the_artist() -> None:
    typesetter = Typesetter(960, 680)

    spacings = [
        typesetter.fit_line("X", MONO_BOLD, (size,), 0, ARTIST_TRACKING)[2]
        for size in ARTIST_SIZES
    ]

    assert spacings == sorted(spacings, reverse=True)
    assert min(spacings) >= 1


@pytest.mark.parametrize(
    "text,lines,step,whole",
    [
        ("Flamenco Sketches", 1, 1, True),
        ("It Might As Well Be Swing", 2, 0, True),
        ("Howl's Moving Castle", 1, 2, True),
        ("Gloria's Step", 1, 0, True),
        (
            "Thus Spake Zarathustra: Of the Backworldsmen and Their Great "
            "Longing for the Land of the Setting Sun",
            4,
            6,
            True,
        ),
        (
            " ".join(["Everything Everywhere All At Once Forever And Ever"] * 4),
            4,
            6,
            False,
        ),
    ],
    ids=[
        "one_step_down_to_a_single_line",
        "an_even_wrap_takes_no_step_at_all",
        "a_refused_balance_steps_down_as_far_as_it_takes",
        "a_short_title_keeps_the_largest_size",
        "a_long_title_shrinks_rather_than_being_cut",
        "a_title_past_the_smallest_size_is_cut",
    ],
)
def test_a_title_trades_size_against_the_lines_it_comes_out_on(
    text: str, lines: int, step: int, whole: bool
) -> None:
    fitted, size = _fitted_title(text)

    assert len(fitted) == lines
    assert size == _title_size(TITLE_SIZES[step])
    if whole:
        assert " ".join(fitted) == text
    else:
        assert fitted[-1].endswith("…")


def _fitted_title(text: str) -> tuple[list[str], float]:
    typesetter = Typesetter(960, 680)
    room = 249  # the height a full card leaves the title block
    lines, font = typesetter.fit_title(
        text, SERIF_DISPLAY, TITLE_SIZES, 960 - 2 * typesetter.margin, room
    )
    return lines, font.size


def _title_size(fraction: float) -> float:
    return Typesetter(960, 680).font(SERIF_DISPLAY, fraction).size


def test_every_title_size_stays_above_the_release_title_line_beneath_it() -> None:
    typesetter = Typesetter(960, 680)
    release_title = typesetter.font(SERIF_TEXT, max(RELEASE_TITLE_SIZES))

    smallest = typesetter.font(SERIF_DISPLAY, min(TITLE_SIZES))

    assert smallest.size > release_title.size


def test_a_long_last_played_line_wraps_within_the_margins() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680)
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    last = LastTrackLine(
        "A2",
        "Concerto for Group and Orchestra: Second Movement — Andante",
        "The Royal Philharmonic Orchestra",
    )
    tag_w = typesetter.tracked_w(
        LAST_TAG, typesetter.font(MONO, TAG_SIZE), TAG_TRACKING
    )
    font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    max_w = 960 - 2 * typesetter.margin - tag_w - typesetter.sp(TAG_GAP_STEP)

    lines = status.wrapped(typesetter, last.text, font, max_w)

    assert len(lines) > 1
    assert max(draw.textlength(line, font=font) for line in lines) <= max_w


def test_the_last_played_line_is_elided_past_the_line_cap() -> None:
    typesetter = Typesetter(960, 680)
    last = LastTrackLine("", " ".join(["Everything Everywhere All At Once"] * 8), None)

    font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    lines = status.wrapped(typesetter, last.text, font, 400)

    assert len(lines) == TAGGED_MAX_LINES
    assert lines[-1].endswith("…")


@pytest.mark.parametrize("wanted", [1, 2, 3])
def test_the_last_tag_sits_against_the_middle_of_the_wrapped_block(
    wanted: int,
) -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680)
    image = Image.new("1", (960, 680), 1)
    draw = TextNotingDraw(ImageDraw.Draw(image))
    title = _title_wrapping_to(typesetter, wanted)
    last = LastTrackLine("A2", title, None)

    end_of_side_screen = StatusScreen(StatusKind.END_OF_SIDE, last)
    status.draw_status(
        typesetter, image, cast("ImageDraw", draw), end_of_side_screen, random.Random()
    )

    # The tag is letter-spaced, so it is placed one character at a time.
    tag_y = min(y for text, _, y in draw.placed if len(text) == 1)
    line_ys = sorted(y for text, _, y in draw.placed if "Wordy" in text)
    assert len(line_ys) == wanted

    tag_font = typesetter.font(MONO, TAG_SIZE)
    last_font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    tag_mid = tag_y + typesetter.band_center(tag_font, "H")
    first, last = (
        y + typesetter.band_center(last_font, "x") for y in (line_ys[0], line_ys[-1])
    )

    assert tag_mid - first == pytest.approx(last - tag_mid, abs=1)


class TextNotingDraw:
    def __init__(self, draw: ImageDraw):
        self._draw = draw
        self.placed: list[tuple[str, float, float]] = []

    def text(self, xy: tuple[float, float], text: str, **kwargs: Any) -> None:
        self.placed.append((text, xy[0], xy[1]))
        self._draw.text(xy, text, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._draw, name)


def _title_wrapping_to(typesetter: Typesetter, lines: int) -> str:
    font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    tag_w = typesetter.tracked_w(
        LAST_TAG, typesetter.font(MONO, TAG_SIZE), TAG_TRACKING
    )
    max_w = 960 - 2 * typesetter.margin - tag_w - typesetter.sp(TAG_GAP_STEP)
    for words in range(1, 200):
        title = " ".join(["Wordy"] * words)
        if len(typesetter.wrap(f"A2  {title}", font, max_w)) == lines:
            return title
    raise AssertionError(f"no title wraps to {lines} lines")


def test_a_lift_hands_the_panel_to_the_idle_rotation() -> None:
    assert screen(lifted(), identified_event()) == IdleScreen()


def test_a_blank_leaves_the_panel_white() -> None:
    frame = FrameRenderer(480, 320, config=EinkConfig()).frame(BlankScreen())

    assert frame.image.getextrema() == (255, 255)
    assert frame.strip is None


def test_needle_down_picks_a_different_word_each_time() -> None:
    rng = random.Random(0)

    words = {status.headline(StatusKind.NEEDLE_DOWN, rng) for _ in range(20)}

    assert len(words) > 1
    assert words <= {f"{word}…" for word in NEEDLE_DOWN_VERBS}


def test_every_needle_down_word_fits_the_panel() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680)
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    font = typesetter.font(SERIF_DISPLAY, HEADLINE_SIZE)

    widest = max(draw.textlength(f"{word}…", font=font) for word in NEEDLE_DOWN_VERBS)
    assert widest < 960


def test_a_card_without_a_duration_has_no_strip() -> None:
    frame = FrameRenderer(480, 320, config=EinkConfig()).frame(
        card_screen(duration_ms=None, next_track=None)
    )

    assert frame.strip is None


@pytest.mark.parametrize(
    "track,expected",
    [
        ({"side": "A", "track_position": "A2", "track_index": 2}, "SIDE A · TRACK 2"),
        ({"side": "", "track_position": "3", "track_index": 3}, "TRACK 3"),
        ({"side": "C", "track_position": "C", "track_index": 7}, "SIDE C · TRACK 7"),
        (
            {"side": "AA", "track_position": "AA1", "track_index": 9},
            "SIDE AA · TRACK 1",
        ),
    ],
)
def test_header_names_the_side_and_track(track: dict[str, Any], expected: str) -> None:
    assert card.header_text(card_screen(**track)) == expected


@pytest.mark.parametrize(
    "title,lines",
    [
        ("Gloria's Step", ["Gloria's Step"]),
        ("Freddie Freeloader", ["Freddie", "Freeloader"]),
        ("Little Less Over You", ["Little Less", "Over You"]),
        ("Howl's Moving Castle", ["Howl's Moving", "Castle"]),
        ("It Might as Well Be Swing", ["It Might as", "Well Be Swing"]),
        (
            "Concerto for Group and Orchestra: Second Movement — Andante",
            [
                "Concerto for",
                "Group and",
                "Orchestra:",
                "Second",
                "Movement",
                "— Andante",
            ],
        ),
    ],
)
def test_balancing_evens_the_lines_out_and_never_adds_one(
    title: str, lines: list[str]
) -> None:
    wrapped = _title_wrap(title)

    assert wrapped == lines
    assert " ".join(wrapped) == title


def _title_wrap(text: str, fraction: float = 0.155) -> list[str]:
    typesetter = Typesetter(960, 680)
    font = typesetter.font(SERIF_DISPLAY, fraction)
    width = 960 - 2 * typesetter.margin
    return typesetter.wrap(text, font, width)


async def test_first_paint_is_full_then_progress_ticks_are_partial() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(
        sink,
        identified_event(play_offset_ms=0),
        identified_event(play_offset_ms=90_000),
    )

    assert len(panel.full) == 1
    assert len(panel.partial) == 1


async def test_a_refresh_on_a_sleeping_panel_asks_for_the_full_one_it_will_get() -> (
    None
):
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, config=EinkConfig(min_progress_refresh_s=0), clock=clock)

    await show(sink, identified_event(play_offset_ms=0))
    clock.advance(POLICY.sleep_grace_s)
    await sink.step()
    await show(sink, identified_event(play_offset_ms=90_000))

    assert panel.partial == []
    assert len(panel.full) == 2


async def test_a_repaint_that_changes_nothing_visible_is_skipped() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(
        sink,
        identified_event(play_offset_ms=90_000),
        identified_event(play_offset_ms=90_400),
    )

    assert len(panel.full) == 1
    assert panel.partial == []


async def test_an_unidentified_track_keeps_the_prior_screen() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(sink, needle_dropped(), unidentified_event())

    assert len(panel.full) == 1
    assert panel.partial == []


async def test_silence_is_not_shown_so_the_track_screen_holds_through_a_gap() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(sink, identified_event(), gap())

    assert len(panel.full) == 1
    assert panel.partial == []
    assert painted_screen(sink) == card_screen()


async def test_anti_burn_in_repaints_what_is_on_screen_not_the_latest_event() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, clock=clock)

    await show(sink, identified_event(), gap())
    clock.advance(POLICY.sleep_grace_s)
    await sink.step()
    clock.advance(POLICY.anti_burn_in_s)
    await sink.step()

    assert painted_screen(sink) == card_screen()
    assert len(panel.full) == 2


async def test_a_gap_does_not_cost_the_run_out_screen_its_last_track() -> None:
    clock = fakes.Clock()
    sink = sink_with(
        FakePanel(), policy=replace(POLICY, side_ending_grace_s=5), clock=clock
    )

    await show(
        sink,
        identified_event(),
        gap(),
        side_ran_out(),
    )
    clock.advance(5)
    await sink.step()

    assert shown_status_screen(sink).last_track_line == _LAST_TRACK_LINE


async def test_a_blank_screen_ends_the_playback_so_no_last_track_is_kept() -> None:
    sink = sink_with(FakePanel(), policy=replace(POLICY, end_of_side_standing_s=0))

    await show(
        sink,
        identified_event(),
        lifted(),
        needle_dropped(),
    )

    assert shown_status_screen(sink).last_track_line is None


async def test_the_end_of_side_screen_stands_before_the_panel_blanks() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(
        sink,
        identified_event(),
        side_ran_out(),
        side_over(),
    )

    assert len(panel.full) == 2
    assert painted_screen(sink) == screen(side_ran_out(), identified_event())


async def test_the_rotation_follows_the_end_of_side_once_its_standing_time_elapses(
    tmp_path: Path,
) -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel,
        policy=replace(POLICY, end_of_side_standing_s=60),
        clock=clock,
        idle_screens=idle_screens_over_a_history(tmp_path),
    )

    await show(
        sink,
        identified_event(),
        side_ran_out(),
        side_over(),
    )
    assert len(panel.full) == 2

    clock.advance(60)
    await sink.step()

    assert len(panel.full) == 3
    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_a_side_flipped_at_once_never_costs_a_flash_to_say_it_ended() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(
        sink,
        identified_event(),
        side_ran_out(),
        needle_dropped(),
    )

    assert len(panel.full) == 2
    assert painted_screen(sink) == screen(needle_dropped(), identified_event())


async def test_music_returning_unidentified_runs_the_held_bar_out_to_the_end() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(sink, identified_event(play_offset_ms=355_000), unidentified_event())

    assert len(panel.partial) == 1
    assert elapsed_ms(painted_screen(sink)) == 360_000


async def test_a_bar_far_from_its_end_is_not_run_out() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(sink, identified_event(play_offset_ms=180_000), unidentified_event())

    assert panel.partial == []
    assert elapsed_ms(painted_screen(sink)) == 180_000


def elapsed_ms(screen: Screen) -> int:
    progress = bar(screen)
    assert progress is not None
    return progress.elapsed_ms


async def test_an_unidentified_track_is_held_then_shown_on_the_fallback() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel, policy=replace(POLICY, unidentified_grace_s=60), clock=clock
    )

    await show(sink, unidentified_event())

    assert panel.full == []

    clock.advance(60)
    await sink.step()

    assert len(panel.full) == 1
    assert shown_status_screen(sink).kind is StatusKind.UNIDENTIFIED


async def test_identification_supersedes_the_held_unidentified_screen() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel, policy=replace(POLICY, unidentified_grace_s=60), clock=clock
    )

    await show(sink, unidentified_event(), identified_event())

    clock.advance(60)
    await sink.step()

    assert len(panel.full) == 1
    assert isinstance(painted_screen(sink), CardScreen)


async def test_another_unidentified_track_leaves_the_unidentified_screen_alone() -> (
    None
):
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel, policy=replace(POLICY, unidentified_grace_s=60), clock=clock
    )
    await show(sink, unidentified_event())
    clock.advance(60)
    await sink.step()
    clock.advance(POLICY.sleep_grace_s)
    await sink.step()

    await show(sink, gap(), unidentified_event())
    clock.advance(60)
    await sink.step()

    assert len(panel.full) == 1


async def test_a_track_change_forces_a_full_refresh() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(
        sink,
        identified_event(track_index=2, track_title="Gloria's Step"),
        identified_event(track_index=3, track_title="Solar"),
    )

    assert len(panel.full) == 2
    assert panel.partial == []


async def test_ghosting_is_cleared_with_a_full_refresh_after_the_partial_cap() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    cap = POLICY.max_partials
    ticks = [identified_event(play_offset_ms=1000 * (i + 1)) for i in range(cap)]
    await show(sink, identified_event(play_offset_ms=0), *ticks)
    await show(sink, identified_event(play_offset_ms=999_000))

    assert len(panel.partial) == cap
    assert len(panel.full) == 2


async def test_a_quarter_turn_paints_the_panel_native_size_in_full() -> None:
    panel = FakePanel(width=480, height=320)
    sink = sink_with(RotatedPanel(panel, 90))

    await show(
        sink,
        identified_event(play_offset_ms=1000),
        identified_event(play_offset_ms=90_000),
    )

    assert [frame.size for frame in panel.full] == [(480, 320)] * 2
    assert panel.partial == []


def test_a_half_turn_puts_the_strip_where_the_panel_will_paint_it() -> None:
    panel = FakePanel(width=480, height=320)
    rotated_panel = RotatedPanel(panel, 180)

    rotated_panel.paint_partial(ImageModule.new("1", (480, 320), 1), Strip(100, 140))

    assert panel.partial[0][1] == Strip(180, 220)


async def test_the_journal_says_the_panel_slept_and_which_frame_woke_it(
    journal_file: Path,
) -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, clock=clock)

    await show(sink, identified_event(), gap())
    clock.advance(POLICY.sleep_grace_s)
    await sink.step()
    clock.advance(POLICY.anti_burn_in_s)
    await sink.step()

    assert [
        (entry["kind"], entry.get("woke")) for entry in journaled(journal_file)
    ] == [
        ("eink.painted", False),
        ("eink.slept", None),
        ("eink.painted", True),
    ]


async def test_the_journal_says_what_asked_for_each_paint(journal_file: Path) -> None:
    clock = fakes.Clock()
    sink = sink_with(FakePanel(), clock=clock)

    await show(sink, needle_dropped(), unidentified_event())
    clock.advance(POLICY.unidentified_grace_s)
    await sink.step()
    await show(sink, identified_event())

    assert [(entry["screen"], entry["cause"]) for entry in journaled(journal_file)] == [
        ("status:needle_down", "event"),
        ("status:unidentified", "grace"),
        ("card", "event"),
    ]


async def test_the_journal_says_the_refresh_the_panel_made_not_the_one_asked_for(
    journal_file: Path,
) -> None:
    panel = FakePanel(refuses_partials=True)
    clock = fakes.Clock()
    sink = sink_with(panel, clock=clock)

    await show(sink, identified_event())
    clock.advance(EinkConfig().min_progress_refresh_s)
    await sink.step()

    assert panel.partial == []
    assert [entry.get("refresh") for entry in journaled(journal_file)] == [
        "full",
        "full",
    ]


async def test_a_turn_before_the_sleep_grace_leaves_the_panel_awake() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, clock=clock)

    await show(sink, identified_event(), gap())
    clock.advance(POLICY.sleep_grace_s - 1)
    await sink.step()
    assert panel.slept == 0

    clock.advance(1)
    await sink.step()
    assert panel.slept == 1


def gap() -> TrackEnded:
    return TrackEnded(occurred_at=datetime.now(UTC))


async def test_the_bar_advances_on_its_cadence_and_an_early_turn_paints_nothing() -> (
    None
):
    panel = FakePanel()
    clock = fakes.Clock()
    config = EinkConfig(min_progress_refresh_s=15)
    sink = sink_with(panel, config=config, clock=clock)

    await show(sink, identified_event(play_offset_ms=0))
    interval = bar_interval_s(
        policy=replace(POLICY, min_progress_refresh_s=config.min_progress_refresh_s),
        showing=card_screen(play_offset_ms=0),
        elapsed_s=0,
        partials=0,
    )
    clock.advance(interval - 1)
    await sink.step()
    assert panel.partial == []

    clock.advance(1)
    await sink.step()
    assert len(panel.partial) == 1
    await sink.step()
    assert len(panel.partial) == 1


async def test_a_static_screen_sleeps_after_the_grace_period() -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(), panel=panel, policy=replace(POLICY, sleep_grace_s=0.05)
    )

    await sink.start()
    try:
        await sink.handle(needle_dropped())
        assert await _wait(lambda: panel.slept >= 1)
    finally:
        await sink.stop()


async def test_a_held_blank_is_not_dropped_by_the_worker() -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(),
        panel=panel,
        policy=replace(POLICY, end_of_side_standing_s=0.2, side_ending_grace_s=0.1),
        idle_screens=IdleScreens(wall_clock=at_noon),
    )

    await sink.start()
    try:
        await sink.handle(side_ran_out())
        assert await _wait(lambda: len(panel.full) == 1)
        await sink.handle(side_over())
        assert await _wait(lambda: len(panel.full) == 2)
    finally:
        await sink.stop()


async def test_a_side_ending_is_painted_though_the_blank_follows_it_at_once() -> None:
    panel = FakePanel()
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.start()
    try:
        await sink.handle(identified_event())
        await sink.handle(side_ran_out())
        await sink.handle(side_over())
        assert await _wait(
            lambda: sink.showing == screen(side_ran_out(), identified_event())
        )

        assert len(panel.full) == 2
    finally:
        await sink.stop()


async def test_a_blank_panel_at_startup_sleeps_after_the_grace() -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(), panel=panel, policy=replace(POLICY, sleep_grace_s=0.05)
    )

    await sink.start()
    try:
        assert await _wait(lambda: panel.slept >= 1)
    finally:
        await sink.stop()

    assert panel.full == []


@pytest.mark.parametrize(
    ("play_offset_ms", "min_progress_refresh_s", "grows"),
    [(30_000, 15, True), (240_000, 15, False), (30_000, 0, False)],
    ids=["a bar with room to grow", "a full bar", "the bar's ticks turned off"],
)
async def test_a_card_is_painted_as_growing_only_while_its_bar_will_tick(
    play_offset_ms: int, min_progress_refresh_s: float, grows: bool
) -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(),
        panel=panel,
        policy=replace(POLICY, min_progress_refresh_s=min_progress_refresh_s),
    )

    await sink.handle(
        identified_event(play_offset_ms=play_offset_ms, duration_ms=240_000)
    )
    await sink.step()

    assert panel.grows == [grows]


async def test_a_status_screen_is_not_painted_as_growing() -> None:
    panel = FakePanel()
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.handle(needle_dropped())
    await sink.step()

    assert panel.grows == [False]


async def test_a_card_with_a_bar_keeps_the_panel_awake() -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(),
        panel=panel,
        policy=replace(POLICY, sleep_grace_s=0.05, min_progress_refresh_s=3600),
    )

    await sink.start()
    try:
        await sink.handle(identified_event(play_offset_ms=0, duration_ms=2_000))
        assert await _wait(lambda: len(panel.full) >= 1)
        await asyncio.sleep(0.15)

        assert panel.slept == 0
    finally:
        await sink.stop()


async def test_stop_blanks_a_frame_then_sleeps_the_panel() -> None:
    panel = FakePanel()
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.start()
    await sink.handle(identified_event())
    assert await _wait(lambda: len(panel.full) >= 1)
    await sink.stop()

    assert len(panel.full) == 2
    assert isinstance(sink.showing, BlankScreen)
    assert panel.slept == 1


async def test_stop_only_sleeps_a_panel_already_blank() -> None:
    panel = FakePanel()
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.start()
    await sink.stop()

    assert panel.full == []
    assert panel.slept == 1


async def test_a_refresh_outlasting_the_grace_leaves_the_panel_as_it_is() -> None:
    panel = SlowPanel()
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.start()
    try:
        await sink.handle(identified_event())
        assert await _wait(panel.refreshing.is_set)
        await sink.stop(deadline_s=0.01)

        assert panel.slept == 0
    finally:
        panel.release.set()


async def test_stop_holds_the_closing_refresh_to_the_same_deadline() -> None:
    panel = SlowPanel(fast_refreshes=1)
    sink = EinkSink(EinkConfig(), panel=panel)

    await sink.start()
    try:
        await sink.handle(identified_event())
        assert await _wait(lambda: len(panel.full) == 1)
        started = time.monotonic()
        await sink.stop(deadline_s=0.1)

        assert time.monotonic() - started < 1
        assert panel.slept == 0
    finally:
        panel.release.set()


async def test_a_sleep_that_raised_leaves_the_worker_painting() -> None:
    panel = SleepFailingPanel()
    sink = EinkSink(
        EinkConfig(), panel=panel, policy=replace(POLICY, sleep_grace_s=0.05)
    )

    await sink.start()
    try:
        assert await _wait(lambda: panel.sleeps >= 1, timeout=2.0)
        await sink.handle(identified_event())

        assert await _wait(lambda: len(panel.full) == 1, timeout=2.0)
    finally:
        await sink.stop()


async def test_a_missing_panel_fails_the_start_so_the_sink_is_left_out() -> None:
    sink = EinkSink(EinkConfig(driver="does-not-exist"))

    with pytest.raises(PanelUnavailable, match="does-not-exist"):
        await sink.start()
    await sink.stop()

    assert sink.showing is None


def test_waveshare_full_refresh_sets_a_base_and_arms_partial() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.paint_full(panel_image(epd))
    names = driver_calls(epd)

    assert names == ["init", "display_Base", "init_Part"]
    assert partials_armed(panel, epd)


def test_waveshare_full_refresh_takes_the_gray_waveform_only_for_a_midtone() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.paint_full(panel_image(epd, gray=True))
    names = [c[0] for c in epd.calls]

    assert "init_4GRAY" in names and "TurnOnDisplay_4GRAY" in names
    assert "display_Base" not in names
    assert "init_Part" in names
    assert partials_armed(panel, epd)


def partials_armed(panel: WavesharePanel, epd: Any) -> bool:
    epd.calls.clear()
    panel.paint_partial(panel_image(epd), Strip(0, 8))
    return "TurnOnDisplay_Part" in [name for name, _ in epd.calls]


@pytest.mark.parametrize("gray", [False, True])
def test_every_init_leaves_the_border_held_at_paper(gray: bool) -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.paint_full(panel_image(epd, gray=gray))

    assert set(calls_after_each_init(epd)) == {
        (("send_command", (0x3C,)), ("send_data", (0x60,)))
    }


def calls_after_each_init(epd: Any) -> list[tuple[tuple[str, tuple[Any, ...]], ...]]:
    return [
        tuple(epd.calls[i + 1 : i + 3])
        for i, (name, _) in enumerate(epd.calls)
        if name.startswith("init")
    ]


def test_the_deep_clean_leaves_the_border_on_the_init_that_flashes_it() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.deep_clean()

    assert ("send_command", (0x3C,)) not in epd.calls
    assert "Clear" in driver_calls(epd)


def test_a_gray_refresh_leaves_the_banks_describing_the_whole_panel() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)
    image = large_gray_image(epd)

    panel.paint_full(image)
    names = [c[0] for c in epd.calls]
    after = epd.calls[len(names) - names[::-1].index("TurnOnDisplay_Part") :]
    names = [c[0] for c in after]

    assert names.count("send_data2") == 2
    assert ("send_command", (0x24,)) in after and ("send_command", (0x26,)) in after
    assert "TurnOnDisplay_Part" not in names
    assert ("send_command", (0x20,)) not in after  # no panel update activated
    row_bytes = epd.width // 8
    written = [bytes(c[1][0]) for c in after if c[0] == "send_data2"]
    assert all(len(payload) == epd.height * row_bytes for payload in written)
    assert len(set(written)) == 1
    flattened = written[0]
    midtone_rows = flattened[: 8 * row_bytes]
    white_rows = flattened[8 * row_bytes : 16 * row_bytes]
    assert set(midtone_rows) == set(white_rows) == {0xFF}


def test_the_gray_waveform_paints_only_the_black_joined_to_a_gray() -> None:
    epd = DrivenEpd(swaps_banks=True)
    image = ImageModule.new("L", (epd.width, epd.height), 255)
    joined, apart = (100, 100, 140, 140), (200, 100, 240, 140)
    image.paste(0, joined)
    image.paste(85, (99, 100, 100, 101))
    image.paste(0, apart)

    waveshare(epd).paint_full(image)

    def tones_in(tones: Any, box: tuple[int, int, int, int]) -> set[int]:
        left, top, right, bottom = box
        return set(tones[top:bottom, left:right].flat)

    assert tones_in(epd.gray_waveform_tones, joined) == {Tone.GRAY_WAVEFORM_BLACK}
    assert tones_in(epd.gray_waveform_tones, apart) == {Tone.WHITE}
    assert tones_in(epd.tones, joined) == {Tone.PARTIAL_BLACK}
    assert tones_in(epd.tones, apart) == {Tone.PARTIAL_BLACK}


def test_a_driver_without_a_partial_waveform_table_still_paints_black() -> None:
    epd: Any = DrivenEpd(swaps_banks=True)
    epd.Lut_Partial = None
    image = gray_card_frame(epd, 30_000).image

    waveshare(epd).paint_full(image)

    assert set(epd.tones[shades_of(image) == 0].tolist()) == {Tone.GRAY_WAVEFORM_BLACK}


class Tone(IntEnum):
    """The last waveform to drive a pixel, and the shade it drove it to.

    It leaves out how many times the pixel was driven, which shifts black
    slightly on the real panel.
    """

    GRAY_WAVEFORM_BLACK = auto()
    """Lighter than PARTIAL_BLACK on the real panel."""
    PARTIAL_BLACK = auto()
    DARK_GRAY = auto()
    LIGHT_GRAY = auto()
    WHITE = auto()


@pytest.mark.parametrize(
    ("grows", "black"),
    [(False, Tone.PARTIAL_BLACK), (True, Tone.GRAY_WAVEFORM_BLACK)],
)
def test_a_gray_frame_ends_in_partial_waveform_black_at_once_unless_it_grows(
    grows: bool, black: Tone
) -> None:
    epd = DrivenEpd(swaps_banks=True)
    image = gray_card_frame(epd, 30_000).image

    waveshare(epd).paint_full(image, grows=grows)

    shades = shades_of(image)
    assert set(epd.tones[shades == 0].tolist()) == {black}
    assert set(epd.tones[shades == 1].tolist()) == {Tone.DARK_GRAY}
    assert set(epd.tones[shades == 2].tolist()) == {Tone.LIGHT_GRAY}
    assert set(epd.tones[shades == 3].tolist()) == {Tone.WHITE}


def test_a_large_gray_area_drives_only_the_black_pixels_again() -> None:
    epd = FakeEpd()
    image = large_gray_image(epd)
    for top, shade in ((8, 0), (16, 85)):
        image.paste(shade, (0, top, epd.width, top + 8))

    waveshare(epd).paint_full(image)
    names = [c[0] for c in epd.calls]
    deepen = epd.calls[names.index("Lut") : names.index("TurnOnDisplay_Part")]
    new, old = (
        bytes(deepen[i + 1][1][0])
        for i, c in enumerate(deepen)
        if c in (("send_command", (0x24,)), ("send_command", (0x26,)))
    )

    row_bytes = epd.width // 8
    stripes = [slice(i * 8 * row_bytes, (i + 1) * 8 * row_bytes) for i in range(4)]
    light_gray, black, dark_gray, white = stripes
    for stripe in (light_gray, dark_gray, white):
        assert new[stripe] == old[stripe]
    assert set(new[black]) == {0x00} and set(old[black]) == {0xFF}


@pytest.mark.parametrize("swaps_banks", [False, True])
@pytest.mark.parametrize("grown_to_ms", [(60_000,), (60_000, 90_000)])
def test_a_growing_bar_drives_all_of_a_cards_ink_through_the_partial_waveform(
    grown_to_ms: tuple[int, ...], swaps_banks: bool
) -> None:
    epd = DrivenEpd(swaps_banks=swaps_banks)
    panel = waveshare(epd)
    grown = [gray_card_frame(epd, play_offset_ms) for play_offset_ms in grown_to_ms]
    panel.paint_full(gray_card_frame(epd, 30_000).image, grows=True)

    refreshed_in_part = [
        panel.paint_partial(frame.image, progress_strip(frame)) for frame in grown
    ]

    assert all(refreshed_in_part)
    black, dark_gray, light_gray, white = (
        set(epd.tones[shades_of(grown[-1].image) == shade].tolist())
        for shade in range(4)
    )
    assert black == {Tone.PARTIAL_BLACK}
    assert dark_gray == {Tone.DARK_GRAY}
    assert light_gray == {Tone.LIGHT_GRAY}
    assert white == {Tone.WHITE}


def gray_card_frame(epd: Any, play_offset_ms: int) -> Frame:
    renderer = FrameRenderer(epd.width, epd.height, config=EinkConfig(grayscale=True))
    return renderer.frame(
        card_screen(play_offset_ms=play_offset_ms, duration_ms=240_000)
    )


def test_a_gray_refresh_stops_the_partial_waveform_driving_held_pixels() -> None:
    epd = FakeEpd()

    waveshare(epd).paint_full(panel_image(epd, gray=True))
    loaded = [c[1][0] for c in epd.calls if c[0] == "Lut"]

    assert len(loaded) == 1
    lut = loaded[0]
    row = 10
    for held in (0, 3):
        assert set(lut[held * row : (held + 1) * row]) == {0x00}
    assert lut[2 * row : 3 * row] == FakeEpd.Lut_Partial[2 * row : 3 * row]
    assert lut[5 * row :] == FakeEpd.Lut_Partial[5 * row :]


def test_the_bilevel_path_keeps_the_stock_waveform() -> None:
    epd = FakeEpd()

    waveshare(epd).paint_full(panel_image(epd))

    assert not [c for c in epd.calls if c[0] == "Lut"]


@pytest.mark.parametrize(
    ("ink_rows", "expected"),
    [
        (8, ["init", "Clear", "display_Base", "init_Part"]),
        (0, ["init", "display_Base", "init_Part"]),
    ],
)
def test_waking_from_sleep_clears_once_unless_the_frame_is_white(
    ink_rows: int, expected: list[str]
) -> None:
    epd = FakeEpd()
    panel = waveshare(epd)
    image = panel_image(epd)
    image.paste(0, (0, 0, epd.width, ink_rows))
    panel.sleep()
    epd.calls.clear()

    panel.paint_full(image)

    assert driver_calls(epd) == expected


@pytest.mark.parametrize("woken", [False, True])
def test_a_frame_with_a_large_gray_area_is_cleared_through_black_first(
    woken: bool,
) -> None:
    epd = FakeEpd()
    panel = waveshare(epd)
    if woken:
        panel.sleep()
    epd.calls.clear()

    panel.paint_full(large_gray_image(epd))
    names = driver_calls(epd)

    assert names[: names.index("init_4GRAY")] == ["init", "display", "Clear"]
    black = next(c[1][0] for c in epd.calls if c[0] == "display")
    assert set(black) == {0x00}


def test_opening_the_panel_refreshes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    epd = FakeEpd()

    opened_waveshare(epd, monkeypatch)

    assert driver_calls(epd) == ["init"]


@pytest.mark.parametrize(
    ("gray_rows", "cleared"),
    [(0, ["init", "Clear"]), (64, ["init", "display", "Clear"])],
)
def test_the_first_paint_after_opening_clears_the_panel_once(
    monkeypatch: pytest.MonkeyPatch, gray_rows: int, cleared: list[str]
) -> None:
    epd = FakeEpd()
    panel = opened_waveshare(epd, monkeypatch)
    image = panel_image(epd, gray=True)
    image.paste(170, (0, epd.height - gray_rows, epd.width, epd.height))
    epd.calls.clear()

    panel.paint_full(image)
    names = driver_calls(epd)

    assert names[: names.index("init_4GRAY")] == cleared


def large_gray_image(epd: Any) -> Image:
    image = panel_image(epd, gray=True)
    image.paste(170, (0, epd.height - epd.height // 10, epd.width, epd.height))
    return image


def test_every_full_refresh_of_the_driver_takes_the_room_temperature_waveform() -> None:
    epd = RefreshingEpd()
    panel = waveshare(epd)

    panel.paint_full(panel_image(epd))
    panel.paint_full(large_gray_image(epd))

    room_temperature_refresh = [
        ("send_command", (0x1A,)),
        ("send_data", (25,)),
        ("send_data", (0x00,)),
        ("send_command", (0x22,)),
        ("send_data", (0xD7,)),
        ("send_command", (0x20,)),
        ("ReadBusy", ()),
    ]
    assert refreshes_of_full_paints(epd) == [
        ("display_Base", room_temperature_refresh),
        ("display", room_temperature_refresh),
        ("Clear", room_temperature_refresh),
    ]


def refreshes_of_full_paints(
    epd: Any,
) -> list[tuple[str, list[tuple[str, tuple[Any, ...]]]]]:
    return [
        (name, epd.calls[i + 1 : i + 8])
        for i, (name, _) in enumerate(epd.calls)
        if name in ("Clear", "display", "display_Base")
    ]


def test_a_clear_through_black_runs_before_the_border_is_held() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)
    epd.calls.clear()

    panel.paint_full(large_gray_image(epd))

    cleared_at = [name for name, _ in epd.calls].index("Clear")
    assert epd.calls.index(("send_command", (0x3C,))) > cleared_at


def test_a_frame_gray_only_at_its_type_is_not_cleared_through_black() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.paint_full(panel_image(epd, gray=True))

    assert "display" not in driver_calls(epd) and "Clear" not in driver_calls(epd)


def driver_calls(epd: Any) -> list[str]:
    return [name for name, _ in epd.calls if name not in ("send_command", "send_data")]


def test_waveshare_partial_refresh_addresses_rows_with_the_full_high_byte() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)
    panel.paint_full(panel_image(epd))
    epd.calls.clear()

    # Row 530 puts 2 in the Y start's high byte, which the driver's own
    # addressing masks with `& 0x01`.
    panel.paint_partial(panel_image(epd), Strip(530, 564))
    calls = epd.calls

    y_window = calls[calls.index(("send_command", (0x45,))) + 1 :][:4]  # RAM Y window
    assert y_window == [
        ("send_data", (18,)),
        ("send_data", (2,)),
        ("send_data", (563 & 0xFF,)),
        ("send_data", (563 >> 8,)),
    ]
    names = [c[0] for c in calls]
    assert (
        names.index("send_command")
        < names.index("send_data2")
        < names.index("TurnOnDisplay_Part")
    )


def test_waveshare_partial_refresh_falls_back_to_full_when_unarmed() -> None:
    epd = FakeEpd()
    panel = waveshare(epd)

    panel.paint_partial(panel_image(epd), Strip(530, 564))
    names = [c[0] for c in epd.calls]

    assert "display_Base" in names
    assert "TurnOnDisplay_Part" not in names


def test_waveshare_deep_clean_cycles_black_and_white_then_sleeps() -> None:
    epd = FakeEpd()

    waveshare(epd).deep_clean()
    names = [c[0] for c in epd.calls]

    assert names.count("display") == names.count("Clear") > 1
    assert names.index("display") < names.index("Clear") < names.index("sleep")
    assert names[-1] == "sleep"


def test_a_deep_clean_that_fails_still_sleeps_the_panel() -> None:
    epd = FakeEpd()
    epd.init = _raising(OSError(9, "Bad file descriptor"))
    pins = PinLog()

    with pytest.raises(OSError):
        waveshare(epd, pins=pins).deep_clean()

    assert "sleep" in [c[0] for c in epd.calls]
    assert pins == [(8, ("op", "dl"))]


def test_sleeping_parks_the_chip_select_low() -> None:
    pins = PinLog()

    waveshare(FakeEpd(), pins=pins).sleep()

    assert pins == [(8, ("op", "dl"))]


def test_refreshing_gives_the_chip_select_back_to_the_spi_controller() -> None:
    pins = PinLog()
    panel = waveshare(epd := FakeEpd(), pins=pins)

    panel.sleep()
    panel.paint_full(panel_image(epd))

    assert pins == [(8, ("op", "dl")), (8, ("a0",))]


def test_a_panel_already_asleep_is_not_slept_again() -> None:
    pins = PinLog()
    panel = waveshare(epd := FakeEpd(), pins=pins)

    panel.sleep()
    panel.sleep()

    assert [c[0] for c in epd.calls].count("sleep") == 1
    assert pins == [(8, ("op", "dl"))]


def test_an_awake_panel_does_not_touch_the_chip_select() -> None:
    pins = PinLog()

    waveshare(epd := FakeEpd(), pins=pins).paint_full(panel_image(epd))

    assert pins == []


def test_parking_is_skipped_when_no_pin_tool_is_available() -> None:
    pins = PinLog(available=False)
    panel = waveshare(epd := FakeEpd(), pins=pins)

    panel.sleep()
    panel.paint_full(panel_image(epd))
    panel.sleep()

    assert [pin for pin, _ in pins] == [8]


def test_waking_reopens_the_spi_device_before_the_first_command() -> None:
    panel = waveshare(epd := FakeEpd(), config := FakeEpdConfig())

    panel.sleep()
    epd.calls.clear()
    panel.paint_full(panel_image(epd))

    assert config.opens == 1


def test_an_awake_panel_is_not_reopened() -> None:
    panel = waveshare(epd := FakeEpd(), config := FakeEpdConfig())

    panel.paint_full(panel_image(epd))
    panel.paint_full(panel_image(epd))

    assert config.opens == 0


def test_a_reopen_that_failed_cuts_the_power_and_the_next_refresh_retries_it() -> None:
    panel = waveshare(epd := FakeEpd(), config := FakeEpdConfig())
    panel.sleep()
    config.module_init = _raising(OSError(16, "Device or resource busy"))

    with pytest.raises(OSError):
        panel.paint_full(panel_image(epd))
    del config.module_init
    panel.paint_full(panel_image(epd))

    assert config.exits == 1
    assert config.opens == 1


def test_a_chip_select_left_parked_fails_the_refresh_with_the_power_cut() -> None:
    pins = PinLog(refuses=("a0",))
    panel = waveshare(epd := FakeEpd(), config := FakeEpdConfig(), pins=pins)
    panel.sleep()

    with pytest.raises(ChipSelectStillParked):
        panel.paint_full(panel_image(epd))

    assert config.exits == 1
    assert "init" not in [c[0] for c in epd.calls]


def test_a_full_refresh_that_failed_leaves_partials_disarmed() -> None:
    panel = waveshare(epd := FakeEpd())
    panel.paint_full(panel_image(epd))
    epd.display_Base = _raising(OSError(5, "Input/output error"))

    with pytest.raises(OSError):
        panel.paint_full(panel_image(epd))
    del epd.display_Base

    assert not partials_armed(panel, epd)


def test_a_partial_refresh_that_failed_makes_the_next_one_full() -> None:
    panel = waveshare(epd := FakeEpd())
    panel.paint_full(panel_image(epd, gray=True))
    refresh = epd.TurnOnDisplay_Part
    epd.TurnOnDisplay_Part = _raising(OSError(5, "Input/output error"))
    with pytest.raises(OSError):
        panel.paint_partial(panel_image(epd), Strip(0, 8))
    epd.TurnOnDisplay_Part = refresh

    refreshed_in_part = panel.paint_partial(panel_image(epd), Strip(0, 8))

    assert not refreshed_in_part


def test_an_open_whose_init_failed_sleeps_the_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    epd = FakeEpd()
    epd.init = _raising(OSError(5, "Input/output error"))
    install_driver(epd, monkeypatch)

    assert WavesharePanel.open("epd13in3k") is None
    assert [c[0] for c in epd.calls][-1] == "sleep"


def opened_waveshare(epd: Any, monkeypatch: pytest.MonkeyPatch) -> WavesharePanel:
    install_driver(epd, monkeypatch)
    panel = WavesharePanel.open("epd13in3k")
    assert panel is not None
    return panel


def install_driver(epd: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.SimpleNamespace(EPD=lambda: epd, epdconfig=FakeEpdConfig())

    def driver_module(driver: str) -> types.SimpleNamespace:
        return module

    monkeypatch.setitem(
        sys.modules, "epaper", types.SimpleNamespace(epaper=driver_module)
    )


def test_a_sleep_that_failed_still_leaves_the_bus_to_be_reopened() -> None:
    epd = FakeEpd()
    epd.sleep = _raising(OSError(9, "Bad file descriptor"))
    panel = waveshare(epd, config := FakeEpdConfig())

    panel.sleep()
    panel.paint_full(panel_image(epd))

    assert config.opens == 1


class FakeEpd:
    width = 480
    height = 320
    cs_pin = 8
    Lut_Partial = (
        [0x15]
        + [0x00] * 9
        + [0x2A, 0x88]
        + [0x00] * 8
        + [0x15, 0x44]
        + [0x00] * 8
        + [0x00, 0x08]
        + [0x00] * 8
        + [0x00] * 10
        + [0x00] * 60
    )
    """Shaped like the driver's own: five ten-byte transition rows, then timing. Rows 0
    (black to black) and 3 (white to white) hold a nonzero drive."""

    init: Callable[..., Any]
    sleep: Callable[..., Any]
    Clear: Callable[..., Any]
    display: Callable[..., Any]
    display_Base: Callable[..., Any]
    TurnOnDisplay: Callable[..., Any]
    TurnOnDisplay_Part: Callable[..., Any]

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def record(*args: Any) -> Any:
            self.calls.append((name, args))
            return args[0] if args else None

        return record


class RefreshingEpd(FakeEpd):
    """Ends each full paint in a refresh, as the driver does."""

    def __init__(self) -> None:
        super().__init__()
        self.Clear = self._then_refresh("Clear")
        self.display = self._then_refresh("display")
        self.display_Base = self._then_refresh("display_Base")

    def _then_refresh(self, name: str) -> Callable[..., None]:
        def paint(*args: Any) -> None:
            self.calls.append((name, args))
            self.TurnOnDisplay()

        return paint


class DrivenEpd(FakeEpd):
    """Models the controller's RAM banks and the pixels a gray or partial refresh
    drives. It leaves out the bilevel full refresh."""

    width = 960
    height = 680

    def __init__(self, *, swaps_banks: bool) -> None:
        super().__init__()
        self.tones = np.full((self.height, self.width), Tone.WHITE, dtype=np.uint8)
        self.gray_waveform_tones = self.tones
        """The tones the last gray refresh left, before any partial one."""
        self._swaps_banks = swaps_banks
        self._new = np.ones((self.height, self.width), dtype=np.uint8)
        self._old = self._new.copy()
        self._lut = self.Lut_Partial
        self._command = 0
        self._parameters: list[int] = []
        self._top = 0

    def init_4GRAY(self) -> None:
        self._top = 0

    def init_Part(self) -> None:
        self._lut = self.Lut_Partial

    def Lut(self, lut: list[int]) -> None:
        self._lut = lut

    def send_command(self, command: int) -> None:
        self._command = command
        self._parameters = []

    def send_data(self, data: int) -> None:
        self._parameters.append(data)
        if self._command == 0x4F and len(self._parameters) == 2:
            self._top = self._parameters[0] | self._parameters[1] << 8

    def send_data2(self, data: bytes) -> None:
        rows = np.unpackbits(np.frombuffer(data, dtype=np.uint8)).reshape(
            -1, self.width
        )
        bank = {0x24: self._new, 0x26: self._old}[self._command]
        bank[self._top : self._top + len(rows)] = rows

    def TurnOnDisplay_4GRAY(self) -> None:
        tone_by_old_and_new = np.array(
            [
                [Tone.WHITE, Tone.LIGHT_GRAY],
                [Tone.DARK_GRAY, Tone.GRAY_WAVEFORM_BLACK],
            ],
            dtype=np.uint8,
        )
        self.tones = tone_by_old_and_new[self._old, self._new]
        self.gray_waveform_tones = self.tones

    def TurnOnDisplay_Part(self) -> None:
        drives = np.array(
            [any(self._lut[row * 10 : row * 10 + 10]) for row in range(4)]
        )
        driven = drives[self._old * 2 + self._new]
        pole = np.where(self._new == 0, Tone.PARTIAL_BLACK, Tone.WHITE)
        self.tones = np.where(driven, pole, self.tones)
        if self._swaps_banks:
            self._new, self._old = self._old, self._new


class PinLog(list[tuple[int, tuple[str, ...]]]):
    def __init__(
        self, *, available: bool = True, refuses: tuple[str, ...] | None = None
    ):
        super().__init__()
        self._available = available
        self._refuses = refuses

    def __call__(self, pin: int, *options: str) -> bool:
        self.append((pin, options))
        return self._available and options != self._refuses


def waveshare(
    epd: Any, epdconfig: Any = None, *, pins: PinLog | None = None
) -> WavesharePanel:
    return WavesharePanel(
        epd, epdconfig or FakeEpdConfig(), set_pin=PinLog() if pins is None else pins
    )


class FakeEpdConfig:
    def __init__(self) -> None:
        self.opens = 0
        self.exits = 0

    def module_init(self) -> int:
        self.opens += 1
        return 0

    def module_exit(self) -> None:
        self.exits += 1


def panel_image(epd: Any, *, gray: bool = False) -> Image:
    from PIL import Image

    image = Image.new("L" if gray else "1", (epd.width, epd.height), 255 if gray else 1)
    if gray:
        image.paste(170, (0, 0, epd.width, 8))
    return image


def _raising(error: Exception) -> Callable[..., Any]:
    def fail(*args: Any) -> Any:
        raise error

    return fail


async def test_a_record_running_out_waits_for_the_ending_put_behind_it() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, policy=replace(POLICY, side_ending_grace_s=25), clock=clock)

    await show(sink, identified_event(), record_ran_out())
    assert len(panel.full) == 1

    clock.advance(12)
    await show(sink, _suggested())

    assert len(panel.full) == 2
    assert shown_status_screen(sink).suggestion_line == SUGGESTION_LINE


async def test_the_end_of_a_record_is_painted_once_rather_than_twice() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await sink.handle(identified_event())
    await sink.step()
    await sink.handle(record_ran_out())
    await sink.handle(_suggested())
    await sink.step()

    assert len(panel.full) == 2
    assert shown_status_screen(sink).suggestion_line == SUGGESTION_LINE


async def test_a_blank_never_supersedes_the_screen_in_front_of_it() -> None:
    sink = sink_with(FakePanel())

    await sink.handle(identified_event())
    await sink.step()
    await sink.handle(side_ran_out())
    await sink.handle(side_over())
    await sink.step()
    await sink.step()

    assert shown_status_screen(sink).kind is StatusKind.END_OF_SIDE


async def test_the_end_of_a_record_stands_its_time_then_moves_to_the_rotation(
    tmp_path: Path,
) -> None:
    clock = fakes.Clock()
    sink = sink_with(
        FakePanel(),
        policy=replace(POLICY, idle_interval_s=300),
        clock=clock,
        idle_screens=idle_screens_over_a_history(tmp_path),
    )

    await show(sink, identified_event(), _suggested())
    clock.advance(299)
    await sink.step()
    assert shown_status_screen(sink).suggestion_line == SUGGESTION_LINE

    clock.advance(1)
    await sink.step()

    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_an_end_of_record_with_nothing_to_rotate_to_is_painted_again() -> None:
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(panel, policy=replace(POLICY, idle_interval_s=300), clock=clock)

    await show(sink, identified_event(), _suggested())
    clock.advance(300)
    await sink.step()

    assert len(panel.full) == 3
    assert shown_status_screen(sink).suggestion_line == SUGGESTION_LINE


async def test_the_rotation_waits_out_the_night(tmp_path: Path) -> None:
    clock = fakes.Clock()
    wall_clock = WallClock(clock, datetime(2026, 10, 12, 1, 0, tzinfo=UTC))
    sink = sink_with(
        FakePanel(),
        policy=replace(POLICY, end_of_side_standing_s=60),
        clock=clock,
        wall_clock=wall_clock,
        idle_screens=idle_screens_over_a_history(tmp_path, wall_clock),
    )

    await show(sink, identified_event(), side_ran_out(), side_over())
    clock.advance(60)
    await sink.step()
    assert shown_status_screen(sink).kind is StatusKind.END_OF_SIDE

    clock.advance(6 * 3600 - 61)
    await sink.step()
    assert shown_status_screen(sink).kind is StatusKind.END_OF_SIDE

    clock.advance(1)
    await sink.step()
    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_a_lift_at_night_is_painted_at_once(tmp_path: Path) -> None:
    clock = fakes.Clock()
    wall_clock = WallClock(clock, datetime(2026, 10, 12, 3, 0, tzinfo=UTC))
    sink = sink_with(
        FakePanel(),
        clock=clock,
        wall_clock=wall_clock,
        idle_screens=idle_screens_over_a_history(tmp_path, wall_clock),
    )

    await show(sink, identified_event(), lifted())

    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_the_journal_says_when_the_night_stops_the_rotation(
    journal_file: Path,
) -> None:
    clock = fakes.Clock()
    sink = sink_with(
        FakePanel(),
        policy=replace(POLICY, end_of_side_standing_s=60),
        clock=clock,
        wall_clock=WallClock(clock, datetime(2026, 10, 12, 5, 0, tzinfo=UTC)),
    )

    await show(sink, identified_event(), side_ran_out(), side_over())
    clock.advance(60)
    await sink.step()

    assert [
        entry["resumes_in_s"]
        for entry in journaled(journal_file)
        if entry["kind"] == "eink.night"
    ] == [2 * 3600 - 60]


async def test_a_start_shows_the_rotation_from_the_history(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))

    await sink.start()
    try:
        shown = await _wait(lambda: isinstance(sink.showing, ListeningScreen))
    finally:
        await sink.stop()

    assert shown


async def test_a_start_at_night_shows_the_rotation_at_once(tmp_path: Path) -> None:
    clock = fakes.Clock()
    wall_clock = WallClock(clock, datetime(2026, 10, 12, 4, 0, tzinfo=UTC))
    sink = sink_with(
        FakePanel(),
        clock=clock,
        wall_clock=wall_clock,
        idle_screens=idle_screens_over_a_history(tmp_path, wall_clock),
    )

    await sink.start()
    try:
        shown = await _wait(lambda: isinstance(sink.showing, ListeningScreen))
    finally:
        await sink.stop()

    assert shown


async def test_a_start_with_an_empty_history_paints_nothing(tmp_path: Path) -> None:
    panel = FakePanel()
    sink = sink_with(
        panel,
        idle_screens=IdleScreens(history_reader=HistoryReader(tmp_path)),
    )

    await sink.start()
    try:
        painted = await _wait(lambda: bool(panel.full), timeout=0.2)
    finally:
        await sink.stop()

    assert not painted


def idle_screens_over_a_history(
    directory: Path,
    wall_clock: Callable[[], datetime] | None = None,
) -> IdleScreens:
    """Over a history holding a side on each of the four evenings before, so
    the listening screen has days enough to draw."""
    for day in (8, 9, 10, 11):
        began = datetime(2026, 10, day, 20, 40, tzinfo=UTC)
        ended = datetime(2026, 10, day, 20, 59, tzinfo=UTC)
        write_playback(
            directory, fakes.history_playback(fakes.ENDED_RELEASE, began, ended)
        )
        write_listen(directory, fakes.history_listen(fakes.ENDED_RELEASE, began, ended))
    return IdleScreens(
        history_reader=HistoryReader(directory),
        wall_clock=wall_clock or at_noon,
        zone=UTC,
    )


class WallClock:
    """The wall clock moving with a monotonic one, from ``start``."""

    def __init__(self, clock: fakes.Clock, start: datetime):
        self._clock = clock
        self._start = start

    def __call__(self) -> datetime:
        return self._start + timedelta(seconds=self._clock.now)


async def test_a_record_going_on_replaces_what_to_play_next_at_once() -> None:
    sink = sink_with(FakePanel())

    await show(sink, identified_event(), _suggested())
    await show(sink, needle_dropped())

    assert painted_screen(sink) == screen(needle_dropped())


async def test_a_lift_hands_the_panel_to_the_rotation_at_once(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))

    await show(sink, identified_event(), lifted())

    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_the_rotation_moves_from_listening_to_the_distance(
    tmp_path: Path,
) -> None:
    clock = fakes.Clock()
    sink = sink_with(
        FakePanel(),
        policy=replace(POLICY, idle_interval_s=300),
        clock=clock,
        idle_screens=idle_screens_over_a_history(tmp_path),
    )
    await show(sink, identified_event(), lifted())
    assert isinstance(painted_screen(sink), ListeningScreen)

    clock.advance(300)
    await sink.step()

    assert isinstance(painted_screen(sink), DistanceScreen)


@pytest.mark.parametrize("ended", [False, True], ids=["needle lifted", "side ended"])
async def test_after_a_record_the_rotation_returns_to_a_screen_cut_short(
    tmp_path: Path, ended: bool
) -> None:
    clock = fakes.Clock()
    sink = sink_rotating_every_300_s(tmp_path, clock)
    await show(sink, identified_event(), lifted())
    clock.advance(300)
    await sink.step()
    assert isinstance(painted_screen(sink), DistanceScreen)

    clock.advance(149)
    if ended:
        await play_a_side(sink, clock)
    else:
        await show(sink, needle_dropped(), identified_event(), lifted())

    assert isinstance(painted_screen(sink), DistanceScreen)


async def test_after_a_record_the_rotation_goes_on_past_a_screen_seen_half_its_time(
    tmp_path: Path,
) -> None:
    clock = fakes.Clock()
    sink = sink_rotating_every_300_s(tmp_path, clock)
    await show(sink, identified_event(), lifted())
    assert isinstance(painted_screen(sink), ListeningScreen)

    clock.advance(150)
    await play_a_side(sink, clock)

    assert isinstance(painted_screen(sink), DistanceScreen)


def sink_rotating_every_300_s(directory: Path, clock: fakes.Clock) -> EinkSink:
    return sink_with(
        FakePanel(),
        policy=replace(POLICY, idle_interval_s=300, end_of_side_standing_s=60),
        clock=clock,
        idle_screens=idle_screens_over_a_history(directory),
    )


async def play_a_side(sink: EinkSink, clock: fakes.Clock) -> None:
    """Through its end of side and the 60 s it stands."""
    await show(sink, needle_dropped(), identified_event(), side_ran_out(), side_over())
    clock.advance(60)
    await sink.step()


async def test_a_screen_request_shows_the_next_idle_screen(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")
    assert isinstance(painted_screen(sink), DistanceScreen)


async def test_a_screen_request_is_refused_while_a_record_plays(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event())

    reply = await requested_screen(sink)

    assert reply == ScreenRefused("a record is playing")
    assert isinstance(painted_screen(sink), CardScreen)


async def test_a_screen_request_is_painted_at_night(tmp_path: Path) -> None:
    clock = fakes.Clock()
    wall_clock = WallClock(clock, datetime(2026, 10, 12, 4, 0, tzinfo=UTC))
    sink = sink_with(
        FakePanel(),
        clock=clock,
        wall_clock=wall_clock,
        idle_screens=idle_screens_over_a_history(tmp_path, wall_clock),
    )
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")


async def test_a_screen_request_with_nothing_to_show_says_so(tmp_path: Path) -> None:
    history_reader = HistoryReader(tmp_path)
    sink = sink_with(
        FakePanel(), idle_screens=IdleScreens(history_reader=history_reader)
    )
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink)

    assert reply == ScreenRefused("the idle rotation has nothing to show")


@pytest.mark.parametrize("slot", [None, IdleSlot.COLLECTION])
async def test_a_screen_request_with_the_history_off_says_so(
    slot: IdleSlot | None,
) -> None:
    sink = sink_with(FakePanel())
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink, slot)

    assert reply == ScreenRefused("the history is off")


async def test_a_screen_request_made_as_an_event_arrives_is_answered(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await sink.start()
    try:
        await sink.handle(lifted())
        reply = await asyncio.wait_for(sink.next_screen(), timeout=2)
    finally:
        await sink.stop()

    assert isinstance(reply, ScreenShown)


async def test_a_paint_that_failed_before_a_screen_request_is_not_its_answer(
    tmp_path: Path,
) -> None:
    panel = FakePanel()
    sink = sink_with(
        panel, idle_screens=IdleScreens(history_reader=HistoryReader(tmp_path))
    )
    paint_full = panel.paint_full
    panel.paint_full = _raising(OSError(5, "Input/output error"))
    await show(sink, identified_event())
    panel.paint_full = paint_full
    await show(sink, lifted())

    reply = await requested_screen(sink)

    assert reply == ScreenRefused("the idle rotation has nothing to show")


async def test_a_stop_answers_a_screen_request_still_waiting() -> None:
    sink = sink_with(FakePanel())
    request = asyncio.create_task(sink.next_screen())
    await asyncio.sleep(0)

    await sink.stop()

    assert await request == ScreenRefused("the panel is stopping")


async def test_a_set_screen_request_shows_the_screen_named(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink, IdleSlot.DISTANCE)

    assert reply == ScreenShown("distance")
    assert isinstance(painted_screen(sink), DistanceScreen)


async def test_the_rotation_goes_on_from_a_screen_set(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    await requested_screen(sink, IdleSlot.LISTENING)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")


async def test_a_set_screen_request_with_nothing_to_show_says_so(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())

    reply = await requested_screen(sink, IdleSlot.TRACE)

    assert reply == ScreenRefused("the trace screen has nothing to show")
    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_screens_set_in_turn_leave_the_last_one_showing(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    requests = [
        asyncio.create_task(sink.set_screen(slot))
        for slot in (IdleSlot.DISTANCE, IdleSlot.LISTENING, IdleSlot.DISTANCE)
    ]
    await asyncio.sleep(0)

    await sink.step()
    await sink.step()
    await sink.step()

    assert await asyncio.gather(*requests) == [
        ScreenShown("distance"),
        ScreenShown("listening"),
        ScreenShown("distance"),
    ]
    assert isinstance(painted_screen(sink), DistanceScreen)


async def test_the_rotation_moves_to_a_queued_screen_then_on_from_it(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.LISTENING)

    replies = [await requested_screen(sink), await requested_screen(sink)]

    assert replies == [ScreenShown("listening"), ScreenShown("distance")]


async def test_a_screen_queued_while_a_record_plays_follows_it(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event())

    queued = sink.queue_screen(IdleSlot.DISTANCE)
    await show(sink, lifted())

    assert queued == ScreenQueued(IdleSlot.DISTANCE, None)
    assert isinstance(painted_screen(sink), DistanceScreen)


async def test_a_queued_screen_waits_behind_one_shown_by_request(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.LISTENING)
    await requested_screen(sink, IdleSlot.DISTANCE)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("listening")


async def test_a_queued_screen_with_nothing_to_show_is_dropped(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.TRACE)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")
    assert sink.unqueue_screen() == ScreenUnqueued(None)


async def test_a_queued_screen_that_fails_to_paint_is_dropped(tmp_path: Path) -> None:
    panel = FakePanel()
    sink = sink_with(panel, idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.LISTENING)
    panel.paint_full = _raising(OSError(5, "Input/output error"))

    await requested_screen(sink)

    assert sink.unqueue_screen() == ScreenUnqueued(None)


async def test_a_queued_screen_that_cannot_be_built_gives_way_to_the_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idle_screens = idle_screens_over_a_history(tmp_path)
    sink = sink_with(FakePanel(), idle_screens=idle_screens)
    await show(sink, identified_event(), lifted())
    undrawable = UndrawableScreen(IdleSlot.LISTENING, ValueError("no screen"))
    monkeypatch.setattr(idle_screens, "screen_of", _raising(undrawable))
    sink.queue_screen(IdleSlot.LISTENING)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")


async def test_a_dropped_screen_leaves_the_rotation_its_own_order(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.LISTENING)

    dropped = sink.unqueue_screen()
    reply = await requested_screen(sink)

    assert dropped == ScreenUnqueued(IdleSlot.LISTENING)
    assert reply == ScreenShown("distance")


async def test_a_screen_dropped_while_it_is_built_is_not_painted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    idle_screens = idle_screens_over_a_history(tmp_path)
    sink = sink_with(FakePanel(), idle_screens=idle_screens)
    await show(sink, identified_event(), lifted())
    screen_of = idle_screens.screen_of

    async def dropped_meanwhile(slot: IdleSlot) -> IdleDrawable | None:
        sink.unqueue_screen()
        return await screen_of(slot)

    monkeypatch.setattr(idle_screens, "screen_of", dropped_meanwhile)
    sink.queue_screen(IdleSlot.LISTENING)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("distance")


BUILD_DISTANCE = "now_spinning.notify.eink.idle.distance_screen"
DRAW_DISTANCE = "now_spinning.notify.eink.render.draw_distance"
DRAW_LISTENING = "now_spinning.notify.eink.render.draw_listening"


@pytest.mark.parametrize("broken", [BUILD_DISTANCE, DRAW_DISTANCE])
async def test_the_rotation_goes_on_past_a_screen_that_cannot_be_drawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal_file: Path, broken: str
) -> None:
    clock = fakes.Clock()
    statuses: list[PanelStatus] = []
    panel = FakePanel()
    sink = sink_with(
        panel,
        policy=replace(POLICY, idle_interval_s=300),
        clock=clock,
        idle_screens=idle_screens_over_a_history(tmp_path),
        show_status=statuses.append,
    )
    await show(sink, identified_event(), lifted())
    painted = len(panel.full)
    monkeypatch.setattr(broken, _raising(ValueError("no screen")))

    clock.advance(300)
    await sink.step()
    clock.advance(300)
    await sink.step()

    assert len(panel.full) == painted + 2
    assert isinstance(painted_screen(sink), ListeningScreen)
    assert not statuses[-1].failed
    assert render_failures(journal_file) == ["distance"]


@pytest.mark.parametrize("broken", [BUILD_DISTANCE, DRAW_DISTANCE])
async def test_a_screen_request_goes_on_past_a_screen_that_cannot_be_drawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    monkeypatch.setattr(broken, _raising(ValueError("no screen")))

    reply = await requested_screen(sink)

    assert reply == ScreenShown("listening")


@pytest.mark.parametrize("broken", [BUILD_DISTANCE, DRAW_DISTANCE])
async def test_a_set_screen_request_that_cannot_be_drawn_says_it_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    statuses: list[PanelStatus] = []
    sink = sink_with(
        FakePanel(),
        idle_screens=idle_screens_over_a_history(tmp_path),
        show_status=statuses.append,
    )
    await show(sink, identified_event(), lifted())
    monkeypatch.setattr(broken, _raising(ValueError("no screen")))

    reply = await requested_screen(sink, IdleSlot.DISTANCE)

    assert reply == ScreenRefused("the screen failed to paint; the journal says why")
    assert isinstance(painted_screen(sink), ListeningScreen)
    assert not statuses[-1].failed


async def test_a_queued_screen_that_cannot_be_rendered_gives_way_to_the_rotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    monkeypatch.setattr(DRAW_DISTANCE, _raising(ValueError("no screen")))
    sink.queue_screen(IdleSlot.DISTANCE)

    reply = await requested_screen(sink)

    assert reply == ScreenShown("listening")
    assert sink.unqueue_screen() == ScreenUnqueued(None)


async def test_a_rotation_none_of_whose_screens_can_be_drawn_blanks_until_the_next_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal_file: Path
) -> None:
    clock = fakes.Clock()
    sink = sink_rotating_every_300_s(tmp_path, clock)
    with monkeypatch.context() as broken:
        broken.setattr(DRAW_DISTANCE, _raising(ValueError("no screen")))
        broken.setattr(DRAW_LISTENING, _raising(ValueError("no screen")))
        await show(sink, identified_event(), lifted())
        assert painted_screen(sink) == BlankScreen()
        worked = await sink.step()
        clock.advance(300)
        await sink.step()  # the move
        await sink.step()  # the sleep
        worked_after_the_move = await sink.step()
    clock.advance(300)
    await sink.step()

    assert (worked, worked_after_the_move) == (False, False)
    assert isinstance(painted_screen(sink), ListeningScreen)
    assert render_failures(journal_file) == ["listening", "distance"]


async def test_a_screen_request_none_of_whose_screens_can_be_drawn_says_it_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    monkeypatch.setattr(DRAW_DISTANCE, _raising(ValueError("no screen")))
    monkeypatch.setattr(DRAW_LISTENING, _raising(ValueError("no screen")))

    reply = await requested_screen(sink)

    assert reply == ScreenRefused("the screen failed to paint; the journal says why")


async def test_a_screen_that_fails_again_after_it_was_drawn_is_journaled_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, journal_file: Path
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())

    with monkeypatch.context() as broken:
        broken.setattr(DRAW_DISTANCE, _raising(ValueError("no screen")))
        await requested_screen(sink)
    await requested_screen(sink)
    await requested_screen(sink)
    monkeypatch.setattr(DRAW_DISTANCE, _raising(ValueError("no screen")))
    await requested_screen(sink)

    assert render_failures(journal_file) == ["distance", "distance"]


def render_failures(journal_file: Path) -> list[str | None]:
    """The slot of each failure journaled."""
    return [
        entry["slot"]
        for entry in journaled(journal_file)
        if entry["kind"] == "eink.render_failed"
    ]


async def test_a_screen_queued_on_a_blank_panel_is_shown(tmp_path: Path) -> None:
    write_listen(
        tmp_path,
        fakes.history_listen(
            fakes.ENDED_RELEASE,
            datetime(2026, 10, 11, 20, 40, tzinfo=UTC),
            datetime(2026, 10, 11, 20, 59, tzinfo=UTC),
        ),
    )
    idle_screens = IdleScreens(
        history_reader=HistoryReader(tmp_path), wall_clock=at_noon, zone=UTC
    )
    sink = sink_with(FakePanel(), idle_screens=idle_screens)
    sink.queue_screen(IdleSlot.LISTENING)

    await sink.step()
    await sink.step()

    assert isinstance(painted_screen(sink), ListeningScreen)


async def test_showing_the_queued_screen_by_request_leaves_it_queued(
    tmp_path: Path,
) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.LISTENING)

    await requested_screen(sink, IdleSlot.LISTENING)

    assert sink.unqueue_screen() == ScreenUnqueued(IdleSlot.LISTENING)


async def test_queueing_a_screen_replaces_the_one_queued(tmp_path: Path) -> None:
    sink = sink_with(FakePanel(), idle_screens=idle_screens_over_a_history(tmp_path))
    sink.queue_screen(IdleSlot.CLOCK)

    reply = sink.queue_screen(IdleSlot.TRACE)

    assert reply == ScreenQueued(IdleSlot.TRACE, IdleSlot.CLOCK)


def test_queueing_a_screen_is_refused_with_the_history_off() -> None:
    sink = sink_with(FakePanel())

    assert sink.queue_screen(IdleSlot.CLOCK) == ScreenRefused("the history is off")


async def test_the_panels_status_follows_a_paint_and_the_queue(tmp_path: Path) -> None:
    statuses: list[PanelStatus] = []
    sink = sink_with(
        FakePanel(),
        idle_screens=idle_screens_over_a_history(tmp_path),
        show_status=statuses.append,
    )

    await show(sink, identified_event(), lifted())
    sink.queue_screen(IdleSlot.CLOCK)

    assert "listening" in [status.painting for status in statuses]
    assert statuses[-1] == PanelStatus(
        showing="listening",
        painted_at=at_noon(),
        painting=None,
        failed=False,
        queued=IdleSlot.CLOCK,
        next_slot=IdleSlot.DISTANCE,
        moves_at=at_noon()
        + timedelta(seconds=RefreshPolicy(min_progress_refresh_s=30.0).idle_interval_s),
    )


async def test_a_queued_screen_dropped_without_a_paint_leaves_the_status(
    tmp_path: Path,
) -> None:
    statuses: list[PanelStatus] = []
    sink = sink_with(
        FakePanel(),
        idle_screens=IdleScreens(
            history_reader=HistoryReader(tmp_path), wall_clock=at_noon, zone=UTC
        ),
        show_status=statuses.append,
    )

    await sink.start()
    sink.queue_screen(IdleSlot.CLOCK)
    async with asyncio.timeout(5):
        while statuses[-1].queued is not None:
            await asyncio.sleep(0.01)
    await sink.stop()

    assert IdleSlot.CLOCK in [status.queued for status in statuses]


async def test_the_panels_status_is_told_when_the_sink_starts() -> None:
    statuses: list[PanelStatus] = []
    sink = sink_with(FakePanel(), show_status=statuses.append)

    await sink.start()
    (started, *_) = statuses
    await sink.stop()

    assert started.showing is None


async def test_the_panels_status_says_a_paint_failed() -> None:
    statuses: list[PanelStatus] = []
    panel = FakePanel()
    panel.paint_full = _raising(OSError(5, "Input/output error"))
    sink = sink_with(panel, show_status=statuses.append)

    await show(sink, identified_event())

    assert statuses[-1].failed
    assert statuses[-1].painting is None


async def test_the_picture_is_of_the_last_frame_painted() -> None:
    panel = FakePanel()
    sink = sink_with(panel)

    await show(sink, identified_event())
    picture = await sink.picture()

    assert picture.png is not None
    with ImageModule.open(BytesIO(picture.png)) as image:
        assert image.tobytes() == panel.full[-1].tobytes()


async def test_there_is_no_picture_before_the_first_paint() -> None:
    picture = await sink_with(FakePanel()).picture()

    assert picture.png is None


async def test_a_failed_paint_leaves_the_picture_as_it_was() -> None:
    panel = FakePanel()
    sink = sink_with(panel)
    await show(sink, identified_event())
    before = await sink.picture()
    panel.paint_full = _raising(OSError(5, "Input/output error"))

    await show(sink, identified_event(), lifted())

    assert await sink.picture() == before


async def requested_screen(sink: EinkSink, slot: IdleSlot | None = None) -> ScreenReply:
    """The request for ``slot``'s screen, or with None the next, answered by the
    turn the worker would take."""
    request = asyncio.create_task(
        sink.next_screen() if slot is None else sink.set_screen(slot)
    )
    await asyncio.sleep(0)
    await sink.step()
    return await request


async def test_a_lift_with_nothing_to_rotate_through_blanks_the_panel() -> None:
    sink = sink_with(FakePanel())

    await show(sink, identified_event(), lifted())

    assert painted_screen(sink) == BlankScreen()


def lifted() -> PlaybackEnded:
    return fakes.ended_playback(NOON)


SUGGESTION_LINE = ReleaseLine(artist="Chet Baker", title="Chet Baker Sings")


def _finished_with_a_fact() -> PlaybackEnded:
    playback_ended = _suggested()
    assert isinstance(playback_ended.ending, RecordEnded)
    return replace(
        playback_ended,
        ending=replace(
            playback_ended.ending,
            fact=Fact(text=FACT_TEXT, shape="long_track_ahead", group="ahead"),
        ),
    )


def _with_fact(text: str) -> PlaybackEnded:
    return side_over(Fact(text=text, shape="long_track_ahead", group="ahead"))


def side_over(fact: Fact | None = None) -> PlaybackEnded:
    return fakes.ended_playback(
        datetime.now(UTC), SideEnded(release=fakes.ENDED_RELEASE, side="A", fact=fact)
    )


FACT_TEXT = "Side B holds the longest track on the album, at 17:29"


def _suggested() -> PlaybackEnded:
    return fakes.ended_playback(
        datetime.now(UTC),
        RecordEnded(
            release=fakes.ENDED_RELEASE,
            side="B",
            suggestion=SuggestedRelease(
                release=CHET_BAKER_SINGS, shared=("Cool Jazz",)
            ),
        ),
    )


CHET_BAKER_SINGS = ReleaseInfo(
    discogs_id=2, artist="Chet Baker", title="Chet Baker Sings", cover_image=None
)


@pytest.mark.parametrize(
    "playback_ended,kind,suggestion,fact",
    [
        (_suggested(), StatusKind.END_OF_RECORD, SUGGESTION_LINE, None),
        (_with_fact(FACT_TEXT), StatusKind.END_OF_SIDE, None, FACT_TEXT),
        (
            fakes.ended_playback(
                datetime.now(UTC), RecordEnded(release=fakes.ENDED_RELEASE, side="B")
            ),
            StatusKind.END_OF_RECORD,
            None,
            None,
        ),
        (
            _finished_with_a_fact(),
            StatusKind.END_OF_RECORD,
            SUGGESTION_LINE,
            FACT_TEXT,
        ),
    ],
    ids=["a_record_to_put_on_next", "a_fact", "a_record_ended_alone", "both"],
)
async def test_the_screen_of_an_ending_shows_what_the_ending_contains(
    playback_ended: PlaybackEnded,
    kind: StatusKind,
    suggestion: ReleaseLine | None,
    fact: str | None,
) -> None:
    sink = sink_with(FakePanel())

    await show(sink, identified_event(), playback_ended)

    status_screen = shown_status_screen(sink)
    assert status_screen.kind is kind
    assert status_screen.last_track_line == _LAST_TRACK_LINE
    assert (status_screen.suggestion_line, status_screen.fact) == (
        suggestion,
        fact,
    )


def shown_status_screen(sink: EinkSink) -> StatusScreen:
    screen = painted_screen(sink)
    assert isinstance(screen, StatusScreen)
    return screen


async def test_a_side_ending_with_a_fact_gives_way_once_its_standing_time_elapses() -> (
    None
):
    panel = FakePanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel, policy=replace(POLICY, end_of_side_standing_s=60), clock=clock
    )

    await show(sink, identified_event(), side_ran_out())
    await show(sink, _with_fact(FACT_TEXT))
    clock.advance(59)
    await sink.step()
    assert isinstance(painted_screen(sink), StatusScreen)

    clock.advance(1)
    await sink.step()

    assert painted_screen(sink) == BlankScreen()


def painted_screen(sink: EinkSink) -> Screen:
    assert sink.showing is not None
    return sink.showing


async def test_the_journal_says_how_long_a_standing_screen_stands(
    journal_file: Path,
) -> None:
    sink = sink_with(FakePanel(), policy=replace(POLICY, end_of_side_standing_s=60))

    await show(sink, identified_event(), side_ran_out())
    await show(sink, _with_fact(FACT_TEXT))

    assert [
        (entry["screen"], entry["standing_s"])
        for entry in journaled(journal_file)
        if entry["kind"] == "eink.standing"
    ] == [("status:end_of_side", 60.0)]


def side_ran_out() -> TrackEnded:
    return TrackEnded(occurred_at=datetime.now(UTC), side_ended=True)


def record_ran_out() -> TrackEnded:
    return TrackEnded(occurred_at=datetime.now(UTC), side_ended=True, record_ended=True)


async def test_a_failing_panel_is_retried_at_a_bounded_rate_and_journaled_once(
    journal_file: Path,
) -> None:
    panel = FailingPanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel,
        policy=replace(POLICY, unidentified_grace_s=10, retry_after_failure_s=60),
        clock=clock,
    )
    await show(sink, unidentified_event())
    clock.advance(10)
    await sink.step()
    assert panel.attempts == 1

    await sink.step()
    await sink.step()
    assert panel.attempts == 1
    clock.advance(60)
    await sink.step()

    assert panel.attempts == 2
    assert [entry["kind"] for entry in journaled(journal_file)] == [
        "eink.render_failed"
    ]


def unidentified_event() -> TrackStarted:
    return TrackStarted(occurred_at=datetime.now(UTC))


def journaled(path: Path) -> list[dict[str, Any]]:
    journal.close()
    return [entry for entry in read(path) if entry["kind"].startswith("eink.")]


async def test_a_panel_that_recovers_is_painted_on_the_next_event() -> None:
    panel = FailingPanel()
    clock = fakes.Clock()
    sink = sink_with(
        panel, policy=replace(POLICY, retry_after_failure_s=60), clock=clock
    )

    await show(sink, needle_dropped())
    assert sink.showing is None
    panel.failing = False
    clock.advance(1)
    await show(sink, identified_event())

    assert sink.showing == screen(identified_event())


def screen(event: PlaybackEvent, previous_event: PlaybackEvent | None = None) -> Screen:
    last_track_line = (
        None if previous_event is None else last_played_after(previous_event, None)
    )
    painted_screen = screen_for(event, last_track_line)
    if (
        isinstance(painted_screen, HeldScreen)
        and painted_screen.fallback_screen is not None
    ):
        return painted_screen.fallback_screen
    return painted_screen


def sink_with(
    panel: Panel,
    config: EinkConfig | None = None,
    policy: RefreshPolicy | None = None,
    clock: fakes.Clock | None = None,
    wall_clock: Callable[[], datetime] | None = None,
    idle_screens: IdleScreens | None = None,
    show_status: Callable[[PanelStatus], None] = lambda _: None,
) -> EinkSink:
    """At noon on a Monday in UTC unless ``wall_clock`` says otherwise, so no
    test runs into the night."""
    wall_clock = wall_clock or at_noon
    return EinkSink(
        config or EinkConfig(),
        panel=panel,
        policy=policy,
        clock=clock or fakes.Clock(),
        idle_screens=idle_screens or IdleScreens(wall_clock=wall_clock, zone=UTC),
        show_status=show_status,
    )


NOON = datetime(2026, 10, 12, 12, 0, tzinfo=UTC)


def at_noon() -> datetime:
    return NOON


async def show(sink: EinkSink, *events: PlaybackEvent) -> None:
    for event in events:
        await sink.handle(event)
        await sink.step()


def needle_dropped() -> PlaybackStarted:
    return PlaybackStarted(occurred_at=datetime.now(UTC))


async def test_a_standing_suggestion_lets_the_panel_sleep_on_the_grace() -> None:
    panel = FakePanel()
    sink = EinkSink(
        EinkConfig(),
        panel=panel,
        policy=replace(POLICY, sleep_grace_s=0.05, idle_interval_s=10),
    )

    await sink.start()
    try:
        await sink.handle(identified_event())
        await sink.handle(_suggested())
        assert await _wait(lambda: panel.slept >= 1, timeout=2.0)
    finally:
        await sink.stop()


class FakePanel(Panel):
    def __init__(
        self, width: int = 480, height: int = 320, *, refuses_partials: bool = False
    ):
        self.width = width
        self.height = height
        self.full: list[Image] = []
        self.grows: list[bool] = []
        self.partial: list[tuple[Image, Strip]] = []
        self.slept = 0
        self.asleep = False
        self._refuses_partials = refuses_partials

    def paint_partial(self, image: Image, strip: Strip) -> bool:
        if self._refuses_partials:
            self.paint_full(image)
            return False
        self.partial.append((image, strip))
        self.asleep = False
        return True

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        self.full.append(image)
        self.grows.append(grows)
        self.asleep = False

    def sleep(self) -> None:
        if not self.asleep:
            self.slept += 1
            self.asleep = True


async def _wait(pred: Callable[[], bool], timeout: float = 5.0) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while not pred() and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    return pred()


class SlowPanel(FakePanel):
    """Refreshes after the first ``fast_refreshes`` hang until released."""

    def __init__(self, *, fast_refreshes: int = 0) -> None:
        super().__init__()
        self.refreshing = threading.Event()
        self.release = threading.Event()
        self._fast_refreshes = fast_refreshes

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        if len(self.full) >= self._fast_refreshes:
            self.refreshing.set()
            self.release.wait(5)
        super().paint_full(image, grows=grows)


class SleepFailingPanel(FakePanel):
    def __init__(self) -> None:
        super().__init__()
        self.sleeps = 0

    def sleep(self) -> None:
        self.sleeps += 1
        raise OSError(5, "Input/output error")


class FailingPanel(FakePanel):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0
        self.failing = True

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        self.attempts += 1
        if self.failing:
            raise OSError("SPI bus is closed")
        super().paint_full(image, grows=grows)


def card_screen(**overrides: Any) -> CardScreen:
    screen = screen_for(identified_event(**overrides), None)
    assert isinstance(screen, CardScreen)
    return screen


def identified_event(**overrides: Any) -> TrackIdentified:
    return TrackIdentified(
        occurred_at=datetime.now(UTC),
        now_playing=fakes.snapshot_with(NOW_PLAYING, **overrides),
    )


@pytest.mark.parametrize(
    "empty_screen",
    [
        replace(card_screen(), up_next=""),
        StatusScreen(StatusKind.UNIDENTIFIED, LastTrackLine("", "", None)),
    ],
    ids=["an empty up next", "an empty last played line"],
)
def test_a_screen_with_an_empty_line_still_draws(empty_screen: Drawable) -> None:
    frame = FrameRenderer(480, 320, config=EinkConfig()).frame(empty_screen)

    assert frame.image.size == (480, 320)
