"""The e-ink sink: rendering, refresh policy (partial vs full), teardown."""

import asyncio
import random
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

import numpy as np
import pytest
from PIL import Image as ImageModule
from PIL.Image import Image
from PIL.ImageDraw import ImageDraw

from record_keeper.analyze.turntable import TurntableState
from record_keeper.config import EinkConfig
from record_keeper.notify.eink import playing, status
from record_keeper.notify.eink.display import (
    _BORDER_WHITE,
    _CLEAR_CYCLES,
    _LUT_HELD_ROWS,
    _LUT_ROW,
    Display,
    RotatedDisplay,
    Strip,
    WaveshareDisplay,
    _levels,
    _pack_mono,
)
from record_keeper.notify.eink.render import Frame, Renderer
from record_keeper.notify.eink.screen import (
    Blank,
    Card,
    Held,
    LastPlayed,
    Screen,
    Status,
    StatusKind,
    bar,
    screen_for,
)
from record_keeper.notify.eink.sink import EinkSink, RefreshPolicy, _Timed
from record_keeper.notify.eink.status import (
    NEEDLE_DOWN_VERBS,
    STATUS_LABELS,
)
from record_keeper.notify.eink.typeset import (
    ALBUM_SIZES,
    ARTIST_SIZES,
    ARTIST_TRACKING,
    LAST_PLAYED_MAX_LINES,
    MONO,
    MONO_BOLD,
    NEXT_SIZES,
    PAIR_MAX_LINES,
    SERIF_DISPLAY,
    SERIF_TEXT,
    TITLE_SIZES,
    Typesetter,
)
from record_keeper.playback import (
    NowPlayingSnapshot,
    PlaybackEnded,
    PlaybackEvent,
    PlaybackStarted,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
    UpNext,
)
from tests.fakes import last_played_of

pytest.importorskip("PIL")

UP_NEXT = UpNext(
    side="A",
    track_position="A3",
    track_index=3,
    track_title="My Man's Gone Now",
    duration_ms=380_000,
)
PLAYING_CONTEXT = NowPlayingSnapshot(
    artist="Bill Evans",
    release_title="Sunday at the Village Vanguard",
    discogs_release_id=1,
    side="A",
    track_position="A2",
    track_index=2,
    track_title="Gloria's Step",
    play_offset_ms=90_000,
    duration_ms=360_000,
    fingerprint_id=None,
    match_similarity=None,
    cover_image=None,
    next_track=UP_NEXT,
)


def playing_event(**overrides: Any) -> TrackIdentified:
    return TrackIdentified(
        occurred_at=datetime.now(UTC),
        now_playing=replace(PLAYING_CONTEXT, **overrides),
    )


def unidentified_event() -> TrackStarted:
    """Playing has been entered but nothing has named the track yet."""
    return TrackStarted(occurred_at=datetime.now(UTC))


def status_event(state: TurntableState) -> PlaybackEvent:
    """The event that puts each status screen up."""
    at = datetime.now(UTC)
    return {
        TurntableState.NEEDLE_DOWN: PlaybackStarted(occurred_at=at),
        TurntableState.RUN_OUT_GROOVE: TrackEnded(occurred_at=at, side_ended=True),
        TurntableState.IDLE: PlaybackEnded(occurred_at=at),
        TurntableState.STOPPED: PlaybackEnded(occurred_at=at),
        TurntableState.SILENCE: TrackEnded(occurred_at=at),
    }[state]


def card(**overrides: Any) -> Card:
    """The now-playing card an identified playing event parses to."""
    screen = screen_for(playing_event(**overrides), None)
    assert isinstance(screen, Card)
    return screen


def progress_strip(frame: Frame) -> Strip:
    """The refresh strip around a card's progress bar."""
    assert frame.progress is not None
    return frame.progress


def screen(state: TurntableState, previous: PlaybackEvent | None = None) -> Screen:
    """The screen a status event parses to, given what played before it."""
    return screen_for(status_event(state), last_played_of(previous))


def painted(sink: EinkSink) -> Screen:
    """What the sink last drew."""
    assert sink._painted is not None
    return sink._painted.screen


def held_status(screen: Screen) -> Status:
    """The fallback a held screen carries."""
    assert isinstance(screen, Held)
    assert screen.fallback is not None
    return screen.fallback


def pending_status(sink: EinkSink) -> Status:
    """The status screen last queued on the sink, held or not."""
    pending = sink._queue[-1]
    if isinstance(pending, Held):
        pending = pending.fallback
    assert isinstance(pending, Status)
    return pending


def elapsed_ms(screen: Screen) -> int:
    """How far the bar on the screen has run."""
    progress = bar(screen)
    assert progress is not None
    return progress.elapsed_ms


class FakeDisplay(Display):
    """A Display that records full/partial refreshes and teardown."""

    def __init__(self, width: int = 480, height: int = 320):
        self.width = width
        self.height = height
        self.full: list[Image] = []
        self.partial: list[tuple[Image, Strip]] = []
        self.slept = 0
        self.closed = False

    def render_full(self, image: Image) -> None:
        self.full.append(image)

    def render_partial(self, image: Image, strip: Strip) -> None:
        self.partial.append((image, strip))

    def clear(self) -> None:
        pass

    def sleep(self) -> None:
        self.slept += 1

    def close(self) -> None:
        self.closed = True


def sink_with(
    display: Display,
    config: EinkConfig | None = None,
    policy: RefreshPolicy | None = None,
) -> EinkSink:
    """A sink over an already-open panel, in whatever orientation it is in."""
    sink = EinkSink(config or EinkConfig(), display=display, policy=policy)
    sink._renderer = Renderer(display.width, display.height, config=sink._config)
    return sink


# -- rendering ----------------------------------------------------------------


@pytest.mark.parametrize(
    "grayscale,mode,ink", [(True, "L", (0, 255)), (False, "1", (0, 1))]
)
def test_playing_frame_is_panel_sized_with_a_full_width_band(
    grayscale: bool, mode: str, ink: tuple[int, int]
) -> None:
    config = EinkConfig(grayscale=grayscale)
    frame = Renderer(480, 320, config=config).frame(card())

    assert frame.image.mode == mode
    assert frame.image.size == (480, 320)
    assert frame.image.getextrema() == ink  # ink was drawn
    # A strip is rows, and it addresses the panel across its whole width.
    assert progress_strip(frame).crop(480) == (
        0,
        progress_strip(frame).top,
        480,
        progress_strip(frame).bottom,
    )


def test_a_grayscale_frame_is_antialiased_everywhere_but_the_progress_band() -> None:
    """The strip is the one region a partial refresh writes, and the bilevel
    waveform it writes under cannot carry a midtone."""
    frame = Renderer(960, 680, config=EinkConfig()).frame(card())
    levels = np.asarray(frame.image) >> 6
    strip = progress_strip(frame)

    assert set(np.unique(levels[strip.top : strip.bottom]).tolist()) <= {0, 3}
    assert set(np.unique(levels).tolist()) == {0, 1, 2, 3}


def test_the_running_time_sits_clear_of_the_band_so_it_keeps_its_antialiasing() -> None:
    """Found by diffing two cards that differ only in their running time: the
    rows that change are the numeral's, and none of them may be in the strip,
    which is flattened to one bit for the partial refresh."""
    # Same fraction either side, so the bar is drawn identically and the only
    # thing that can differ is the numeral: "3:02" against "10:02".
    render = Renderer(960, 680, config=EinkConfig()).frame
    a = render(card(play_offset_ms=91_000, duration_ms=182_000))
    b = render(card(play_offset_ms=301_000, duration_ms=602_000))
    changed = np.where((np.asarray(a.image) != np.asarray(b.image)).any(axis=1))[0]
    y0 = progress_strip(a).top

    assert len(changed) > 0  # the numeral really did move/redraw
    assert changed.max() < y0, "the running time reaches into the refresh strip"
    # And being outside it, it is drawn with the rest of the card's gray.
    numeral = np.asarray(a.image)[changed.min() : changed.max() + 1] >> 6
    assert {1, 2} & set(np.unique(numeral).tolist())


def test_the_band_holds_the_bar_and_nothing_else() -> None:
    """The bar spans the column, so the strip's ink starts at the left margin on
    every row it has any — no text sitting beside it."""
    frame = Renderer(960, 680, config=EinkConfig()).frame(card())
    rows = progress_strip(frame)
    strip = np.asarray(frame.image)[rows.top : rows.bottom]
    margin = Typesetter(960, 680, config=EinkConfig()).sp(8)

    inked = np.where((strip == 0).any(axis=1))[0]
    assert len(inked) > 0
    for row in inked:
        assert np.where(strip[row] == 0)[0].min() == margin


@pytest.mark.parametrize("grayscale,levels", [(True, {0, 1, 2, 3}), (False, {0, 3})])
def test_an_icon_is_as_smooth_as_the_type_beside_it(
    grayscale: bool, levels: set[int]
) -> None:
    """The artwork's alpha is a silhouette with soft edges; only a bilevel panel
    has to throw them away."""
    config = EinkConfig(grayscale=grayscale)
    image = Renderer(960, 680, config=config).frame(card()).image
    disc = np.asarray(image.convert("L").crop((820, 40, 940, 160))) >> 6

    assert set(np.unique(disc).tolist()) == levels


@pytest.mark.parametrize(
    "field", ["track_title", "artist", "release_title", "next_track"]
)
def test_no_field_can_overrun_the_margin(field: str) -> None:
    # The artist is letter-spaced, so measuring it as a plain string
    # under-reads its width and it used to run off the panel.
    long = "Nick Cave and the Bad Seeds featuring the London Session Orchestra"
    value = replace(UP_NEXT, track_title=long)
    image = (
        Renderer(960, 680, config=EinkConfig())
        .frame(card(**{field: long if field != "next_track" else value}))
        .image
    )

    inked = np.where((np.asarray(image.convert("L")) == 0).any(axis=0))[0]
    margin = Typesetter(960, 680, config=EinkConfig()).sp(8)
    assert inked.max() <= image.width - margin


# Every status screen but needle-down carries a fixed label; needle-down's is a
# random verb.
_LABELLED = set(StatusKind) - {StatusKind.NEEDLE_DOWN}

_LAST = LastPlayed("A2", "Gloria's Step", "Bill Evans")


@pytest.mark.parametrize("kind", sorted(StatusKind))
def test_status_screens_render_without_a_band(kind: StatusKind) -> None:
    frame = Renderer(480, 320, config=EinkConfig()).frame(Status(kind, _LAST))

    assert frame.image.size == (480, 320)
    assert frame.image.getextrema() == (0, 255)
    assert frame.progress is None


def test_exactly_the_headlined_screens_have_a_label() -> None:
    # A new kind added without a label would otherwise fail mid-render.
    assert set(STATUS_LABELS) == _LABELLED


@pytest.mark.parametrize("kind", sorted(_LABELLED))
def test_every_status_headline_is_prose_not_a_state_name(kind: StatusKind) -> None:
    label = status.headline(kind, random.Random())

    assert label != kind.value
    assert label[0].isupper()


@pytest.mark.parametrize(
    "name,sizes,tracking",
    [
        (MONO_BOLD, ARTIST_SIZES, ARTIST_TRACKING),
        (SERIF_TEXT, ALBUM_SIZES, 0.0),
        (SERIF_TEXT, NEXT_SIZES, 0.0),
    ],
    ids=["artist", "album", "up-next"],
)
def test_a_line_steps_down_its_scale_before_being_elided(
    name: str, sizes: tuple[float, ...], tracking: float
) -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    max_w = 960 - 2 * typesetter.sp(8)
    # Just past what the largest size holds.
    text = "Wordsworth " * 2
    while typesetter.measure(draw, text, typesetter.font(name, sizes[0]), 0) <= max_w:
        text += "Wordsworth "

    lines, font, spacing = typesetter.fit_line(draw, text, name, sizes, max_w, tracking)

    assert lines == [text.strip()]  # one whole line, not elided
    assert font.size < round(680 * sizes[0])  # it got there by shrinking
    assert typesetter.measure(draw, lines[0], font, spacing) <= max_w


def test_a_pair_line_wraps_only_once_the_whole_scale_has_been_tried() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    artist = "NICK CAVE AND THE BAD SEEDS FEATURING THE LONDON SESSION ORCHESTRA"

    lines, font, spacing = typesetter.fit_line(
        draw, artist, MONO_BOLD, ARTIST_SIZES, 818, ARTIST_TRACKING, PAIR_MAX_LINES
    )

    assert " ".join(lines) == artist  # whole, nothing elided
    assert len(lines) == 2
    # Wrapping buys back the size that fitting on one line had to give up.
    assert font.size == round(680 * max(ARTIST_SIZES))
    assert max(typesetter.measure(draw, line, font, spacing) for line in lines) <= 818


def test_a_pair_line_past_the_last_line_and_size_is_still_elided() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    album = " ".join(["Whatever People Say I Am That's What I'm Not"] * 4)

    lines, font, _ = typesetter.fit_line(
        draw, album, SERIF_TEXT, ALBUM_SIZES, 818, max_lines=PAIR_MAX_LINES
    )

    assert len(lines) == PAIR_MAX_LINES
    assert lines[-1].endswith("…")
    assert font.size == round(680 * min(ALBUM_SIZES))


def test_the_up_next_row_never_wraps() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    long = " ".join(["Whatever People Say I Am That's What I'm Not"] * 4)

    # It sits in fixed space under the bar, so a second line would collide.
    lines, _, _ = typesetter.fit_line(draw, long, SERIF_TEXT, NEXT_SIZES, 668)

    assert len(lines) == 1


def test_letter_spacing_shrinks_with_the_artist() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))

    spacings = [
        typesetter.fit_line(draw, "X", MONO_BOLD, (size,), 0, ARTIST_TRACKING)[2]
        for size in ARTIST_SIZES
    ]

    # max_w of 0 forces the smallest size, so each call reports that size's spacing.
    assert spacings == sorted(spacings, reverse=True)
    assert min(spacings) >= 1


def _title_size(fraction: float) -> float:
    return Typesetter(960, 680, config=EinkConfig()).font(SERIF_DISPLAY, fraction).size


def _fitted_title(text: str) -> tuple[list[str], float]:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    # The room the info block gets on a full playing card, measured once.
    lines, font = typesetter.fit_title(draw, text, 960 - 2 * typesetter.sp(8), 249)
    return lines, font.size


def test_a_title_takes_one_step_down_to_come_out_on_a_single_line() -> None:
    two_lines_at_full_size = "Flamenco Sketches"

    lines, size = _fitted_title(two_lines_at_full_size)

    assert lines == [two_lines_at_full_size]
    assert size == _title_size(TITLE_SIZES[1])


def test_an_evenly_wrapped_title_takes_no_more_than_the_one_step() -> None:
    # It comes out whole three sizes down, but its two lines are even, and even
    # lines are worth more than the size that reaching one line would cost.
    lines, size = _fitted_title("It Might As Well Be Swing")

    assert len(lines) == 2
    assert size == _title_size(TITLE_SIZES[0])


def test_a_title_whose_balance_was_refused_steps_down_as_far_as_it_takes() -> None:
    # No break worth keeping, so the size is the only thing left to trade.
    lines, size = _fitted_title("Howl's Moving Castle")

    assert lines == ["Howl's Moving Castle"]
    assert size < _title_size(TITLE_SIZES[1])


def test_a_long_title_steps_down_the_scale_rather_than_being_cut() -> None:
    short = "Gloria's Step"
    long = (
        "Thus Spake Zarathustra: Of the Backworldsmen and Their Great "
        "Longing for the Land of the Setting Sun"
    )

    _, short_size = _fitted_title(short)
    long_lines, long_size = _fitted_title(long)

    assert " ".join(long_lines) == long  # whole title, nothing elided
    assert long_size < short_size  # it got there by shrinking


def test_every_title_size_stays_above_the_album_line_beneath_it() -> None:
    # A title set smaller than its own album would invert the hierarchy.
    typesetter = Typesetter(960, 680, config=EinkConfig())
    album = typesetter.font(SERIF_TEXT, 0.066)

    smallest = typesetter.font(SERIF_DISPLAY, min(TITLE_SIZES))

    assert smallest.size > album.size


def test_a_title_past_the_smallest_size_is_still_cut() -> None:
    absurd = " ".join(["Everything Everywhere All At Once Forever And Ever"] * 4)

    lines, size = _fitted_title(absurd)

    assert lines[-1].endswith("…")
    assert size == round(680 * min(TITLE_SIZES))


def test_a_long_last_played_line_wraps_within_the_margins() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    last = LastPlayed(
        "A2",
        "Concerto for Group and Orchestra: Second Movement — Andante",
        "The Royal Philharmonic Orchestra",
    )
    # The "LAST" tag shares the line, so the text gets what's left of the width.
    tag_w = typesetter.tracked_w(draw, "LAST", typesetter.font(MONO, 0.03), 4)
    font = typesetter.font(SERIF_TEXT, 0.05)
    max_w = 960 - 2 * typesetter.sp(8) - tag_w - typesetter.sp(3)

    lines = status.last_played(typesetter, draw, last, font, max_w)

    assert len(lines) > 1  # wrapped rather than elided down to one line
    assert max(draw.textlength(line, font=font) for line in lines) <= max_w


def test_the_last_played_line_is_elided_past_the_line_cap() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    last = LastPlayed("", " ".join(["Everything Everywhere All At Once"] * 8), None)

    font = typesetter.font(SERIF_TEXT, 0.05)
    lines = status.last_played(typesetter, draw, last, font, 400)

    assert len(lines) == LAST_PLAYED_MAX_LINES
    assert lines[-1].endswith("…")


def _title_wrapping_to(typesetter: Typesetter, lines: int) -> str:
    """The shortest run of a repeated word that fills exactly ``lines`` lines."""
    from PIL import Image, ImageDraw

    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    font = typesetter.font(SERIF_TEXT, 0.05)
    tag_w = typesetter.tracked_w(draw, "LAST", typesetter.font(MONO, 0.03), 4)
    max_w = 960 - 2 * typesetter.sp(8) - tag_w - typesetter.sp(3)
    for words in range(1, 200):
        title = " ".join(["Wordy"] * words)
        if len(typesetter.wrap(draw, f"A2  {title}", font, max_w)) == lines:
            return title
    raise AssertionError(f"no title wraps to {lines} lines")


class RecordingDraw:
    """An ImageDraw that records where each string was placed, and draws it."""

    def __init__(self, draw: ImageDraw):
        self._draw = draw
        self.placed: list[tuple[str, float, float]] = []

    def text(self, xy: tuple[float, float], text: str, **kwargs: Any) -> None:
        self.placed.append((text, xy[0], xy[1]))
        self._draw.text(xy, text, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._draw, name)


@pytest.mark.parametrize("wanted", [1, 2, 3])
def test_the_last_tag_sits_against_the_middle_of_the_wrapped_block(
    wanted: int,
) -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    image = Image.new("1", (960, 680), 1)
    draw = RecordingDraw(ImageDraw.Draw(image))
    title = _title_wrapping_to(typesetter, wanted)
    last = LastPlayed("A2", title, None)

    end_of_side = Status(StatusKind.END_OF_SIDE, last)
    status.draw_status(
        typesetter, image, cast("ImageDraw", draw), end_of_side, random.Random()
    )

    # The tag is drawn a character at a time (it is letter-spaced); the block's
    # lines are the only multi-character strings carrying the title's words.
    tag_y = min(y for text, _, y in draw.placed if len(text) == 1)
    line_ys = sorted(y for text, _, y in draw.placed if "Wordy" in text)
    assert len(line_ys) == wanted

    tag_font = typesetter.font(MONO, 0.03)
    last_font = typesetter.font(SERIF_TEXT, 0.05)
    # Compare where most of each one's ink sits: the tag's capital strip against the
    # lines' x-height bands, the same pairing the single-line layout uses.
    tag_mid = tag_y + typesetter.band_center(tag_font, "H")
    first, last = (
        y + typesetter.band_center(last_font, "x") for y in (line_ys[0], line_ys[-1])
    )

    assert tag_mid - first == pytest.approx(last - tag_mid, abs=1)


def test_the_resting_state_leaves_the_panel_blank() -> None:
    """Nothing is playing and nothing is held: a white panel retains nothing."""
    resting = screen(TurntableState.IDLE, playing_event())
    assert isinstance(resting, Blank)  # not even the track that just played
    frame = Renderer(480, 320, config=EinkConfig()).frame(resting)

    assert frame.image.getextrema() == (255, 255)  # all white; nothing to retain
    assert frame.progress is None


def test_needle_down_picks_a_different_word_each_time() -> None:
    rng = random.Random(0)

    words = {status.headline(StatusKind.NEEDLE_DOWN, rng) for _ in range(20)}

    assert len(words) > 1  # not one fixed label
    assert words <= {f"{word}…" for word in NEEDLE_DOWN_VERBS}


def test_every_needle_down_word_fits_the_panel() -> None:
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    font = typesetter.font(SERIF_DISPLAY, 0.13)

    # The label is centered at a fixed size, with no shrink-to-fit behind it.
    widest = max(draw.textlength(f"{word}…", font=font) for word in NEEDLE_DOWN_VERBS)
    assert widest < 960


def test_playing_without_duration_has_no_band() -> None:
    frame = Renderer(480, 320, config=EinkConfig()).frame(
        card(duration_ms=None, next_track=None)
    )

    assert frame.progress is None


@pytest.mark.parametrize(
    "track,expected",
    [
        ({"side": "A", "track_position": "A2", "track_index": 2}, "SIDE A · TRACK 2"),
        # Numbered straight through: no side letter, and the number must not
        # stand in for one.
        ({"side": "", "track_position": "3", "track_index": 3}, "TRACK 3"),
        # A side with no number of its own falls back to the tracklist index.
        ({"side": "C", "track_position": "C", "track_index": 7}, "SIDE C · TRACK 7"),
        # A two-letter side (a fourth-plus record) strips as a whole.
        (
            {"side": "AA", "track_position": "AA1", "track_index": 9},
            "SIDE AA · TRACK 1",
        ),
    ],
)
def test_header_names_the_side_and_track(track: dict[str, Any], expected: str) -> None:
    assert playing.header_text(card(**track)) == expected


def _title_wrap(text: str, fraction: float = 0.155) -> tuple[list[str], list[str]]:
    """Wrap ``text`` as the title block would, greedily and balanced."""
    from PIL import Image, ImageDraw

    typesetter = Typesetter(960, 680, config=EinkConfig())
    draw = ImageDraw.Draw(Image.new("1", (960, 680), 1))
    font = typesetter.font(SERIF_DISPLAY, fraction)
    width = 960 - 2 * typesetter.sp(8)
    return (
        typesetter._wrap_greedy(draw, text, font, width),
        typesetter.wrap(draw, text, font, width),
    )


def test_wrapping_evens_out_the_lines_instead_of_stranding_a_word() -> None:
    greedy, balanced = _title_wrap("Little Less Over You")

    assert greedy == ["Little Less Over", "You"]
    assert balanced == ["Little Less", "Over You"]


def test_balancing_is_dropped_when_it_strands_the_short_line_on_top() -> None:
    # Three words of similar length: both splits are lopsided, and evening out
    # picks the one whose short line reads as an orphan rather than a rag.
    greedy, balanced = _title_wrap("Howl's Moving Castle")

    assert greedy == ["Howl's Moving", "Castle"]
    assert balanced == greedy


@pytest.mark.parametrize(
    "title",
    [
        "Gloria's Step",  # fits on one line
        "Freddie Freeloader",  # one word per line already
        "Little Less Over You",
        "It Might as Well Be Swing",
        "Concerto for Group and Orchestra: Second Movement — Andante",
        "Supercalifragilisticexpialidocious",  # single word, wider than the panel
    ],
)
def test_balancing_never_adds_a_line(title: str) -> None:
    # The title block sizes its font to the lines it gets, so an extra line
    # would shrink the type or push the block past the room it was given.
    greedy, balanced = _title_wrap(title)

    assert len(balanced) == len(greedy)
    assert " ".join(balanced) == " ".join(greedy)  # no words lost or reordered


# -- refresh policy -----------------------------------------------------------


async def test_first_paint_is_full_then_progress_ticks_are_partial() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(card(play_offset_ms=0))
    await sink._paint(card(play_offset_ms=90_000))  # same track, later

    assert len(display.full) == 1
    assert len(display.partial) == 1


async def test_a_repaint_that_changes_nothing_visible_is_skipped() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    # Same track, same displayed second: e.g. a redundant re-emit of "playing".
    await sink._paint(card(play_offset_ms=90_000))
    await sink._paint(card(play_offset_ms=90_400))

    assert len(display.full) == 1
    assert display.partial == []


async def test_playing_without_context_keeps_the_prior_screen() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(screen(TurntableState.NEEDLE_DOWN))  # "Cueing" → full refresh
    await sink._paint(screen_for(unidentified_event(), None))

    assert len(display.full) == 1  # the contextless playing frame was skipped
    assert display.partial == []


async def test_silence_is_not_shown_so_the_track_screen_holds_through_a_gap() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(card())  # a track: full refresh
    assert await sink._paint(screen(TurntableState.SILENCE)) is False  # gap skipped

    assert len(display.full) == 1  # still showing the track through the gap
    assert display.partial == []


async def test_anti_burn_in_redraws_what_is_on_screen_not_the_latest_event() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(card())
    # A gap the panel deliberately held through. The anti-burn-in pass forces a
    # redraw, and forcing bypasses the "don't show this" check — so it has to
    # follow what was drawn, or it flashes a screen that was never shown.
    await sink._paint(screen(TurntableState.SILENCE))

    assert painted(sink) == card()


async def test_a_gap_does_not_cost_the_run_out_screen_its_last_track() -> None:
    sink = sink_with(FakeDisplay())
    track = playing_event()

    # playing → silence → run_out_groove: only playing events carry context, so
    # the run-out's immediate predecessor is the contextless gap.
    await sink.handle(track)
    await sink.handle(status_event(TurntableState.SILENCE))
    await sink.handle(status_event(TurntableState.RUN_OUT_GROOVE))

    assert pending_status(sink).last == _LAST


async def test_a_blank_screen_ends_the_run_so_no_last_track_carries_over() -> None:
    sink = sink_with(FakeDisplay())
    track = playing_event()

    await sink.handle(track)
    await sink.handle(status_event(TurntableState.IDLE))  # panel clears
    await sink.handle(status_event(TurntableState.NEEDLE_DOWN))

    assert pending_status(sink).last is None


async def test_the_end_of_side_screen_stands_before_the_panel_blanks() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(screen(TurntableState.RUN_OUT_GROOVE, playing_event()))
    assert await sink._paint(screen(TurntableState.IDLE)) is False

    assert len(display.full) == 1  # still "End of side"
    assert sink._blanking is not None  # the blank is owed, not dropped


async def test_the_panel_blanks_once_the_end_of_side_hold_elapses() -> None:
    display = FakeDisplay()
    sink = sink_with(display, policy=RefreshPolicy(end_of_side_hold_s=0))

    await sink._paint(screen(TurntableState.RUN_OUT_GROOVE, playing_event()))
    assert await sink._paint(screen(TurntableState.IDLE)) is True

    assert len(display.full) == 2
    assert sink._blanking is None


async def test_a_record_going_on_replaces_the_end_of_side_screen_at_once() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(screen(TurntableState.RUN_OUT_GROOVE, playing_event()))
    # The side was flipped well inside the hold: nothing waits on it.
    assert await sink._paint(screen(TurntableState.NEEDLE_DOWN)) is True

    assert len(display.full) == 2
    assert sink._blanking is None


async def test_music_returning_unidentified_runs_the_held_bar_out_to_the_end() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    # The playhead stopped a few seconds short of the listed duration.
    await sink._paint(card(play_offset_ms=355_000))
    assert await sink._paint(screen_for(unidentified_event(), None)) is True

    assert len(display.partial) == 1  # the bar only grew: no flash
    assert elapsed_ms(painted(sink)) == 360_000
    assert sink._deferred is not None  # still held for identification


async def test_a_bar_far_from_its_end_is_not_run_out() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    # Half-played: the screen may well still name the track that just resumed.
    await sink._paint(card(play_offset_ms=180_000))
    assert await sink._paint(screen_for(unidentified_event(), None)) is False

    assert display.partial == []
    assert elapsed_ms(painted(sink)) == 180_000


async def test_unidentified_playing_is_deferred_then_shown_on_the_fallback() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    held = screen_for(unidentified_event(), None)
    assert await sink._paint(held) is False  # held back...
    assert sink._deferred is not None  # ...but remembered
    assert display.full == []

    # The grace elapsed with no identification: the fallback forces it through.
    assert await sink._paint(held_status(held), force=True) is True
    assert sink._deferred is None
    assert len(display.full) == 1


async def test_identification_supersedes_the_deferred_unknown_screen() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(screen_for(unidentified_event(), None))  # deferred
    await sink._paint(card())  # identified track arrives

    assert sink._deferred is None  # deferral cleared; no stale unknown screen
    assert len(display.full) == 1


async def test_a_track_change_forces_a_full_refresh() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    await sink._paint(card(track_index=2, track_title="Gloria's Step"))
    await sink._paint(card(track_index=3, track_title="Solar"))

    assert len(display.full) == 2
    assert display.partial == []


async def test_ghosting_is_cleared_with_a_full_refresh_after_the_partial_cap() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    cap = RefreshPolicy().max_partials
    await sink._paint(card(play_offset_ms=0))  # full
    for i in range(cap):
        await sink._paint(card(play_offset_ms=1000 * (i + 1)))
    # The cap is now reached; the next same-track tick flashes to clear ghosting.
    await sink._paint(card(play_offset_ms=999_000))

    assert len(display.partial) == cap
    assert len(display.full) == 2


async def test_rotation_yields_the_panel_native_size() -> None:
    panel = FakeDisplay(width=480, height=320)
    sink = sink_with(RotatedDisplay(panel, 90))

    await sink._paint(card())

    assert panel.full[-1].size == (480, 320)


async def test_a_quarter_turn_draws_in_full_rather_than_a_band_on_its_side() -> None:
    panel = FakeDisplay(width=480, height=320)
    sink = sink_with(RotatedDisplay(panel, 90))

    await sink._paint(card(play_offset_ms=1000))
    await sink._paint(card(play_offset_ms=90_000))

    assert panel.partial == []
    assert len(panel.full) == 2


def test_a_half_turn_puts_the_band_where_the_panel_will_draw_it() -> None:
    panel = FakeDisplay(width=480, height=320)
    turned = RotatedDisplay(panel, 180)

    turned.render_partial(ImageModule.new("1", (480, 320), 1), Strip(100, 140))

    assert panel.partial[0][1] == Strip(180, 220)


async def test_a_forced_repaint_redraws_even_when_nothing_changed() -> None:
    display = FakeDisplay()
    sink = sink_with(display)

    assert await sink._paint(screen(TurntableState.IDLE)) is True
    assert await sink._paint(screen(TurntableState.IDLE)) is False  # deduped
    assert await sink._paint(screen(TurntableState.IDLE), force=True) is True

    assert len(display.full) == 2


def test_progressing_only_while_the_bar_advances() -> None:
    sink = sink_with(FakeDisplay())
    sink._current = _Timed(card(), 0.0)
    assert sink._progressing()

    sink._current = _Timed(screen(TurntableState.IDLE), 0.0)
    assert not sink._progressing()

    sink._current = _Timed(card(duration_ms=None), 0.0)
    assert not sink._progressing()  # no running time → no bar to advance

    off = sink_with(FakeDisplay(), EinkConfig(min_progress_refresh_s=0))
    off._current = _Timed(card(), 0.0)
    assert not off._progressing()  # bar disabled → treated as static


def test_a_bar_drawn_full_stops_ticking_so_the_panel_can_sleep() -> None:
    sink = sink_with(FakeDisplay())
    playing = card(duration_ms=200_000)
    sink._current = _Timed(playing, 0.0)

    sink._painted = _Timed(card(play_offset_ms=100_000, duration_ms=200_000), 0.0)
    assert sink._progressing()  # halfway: still somewhere to advance to

    sink._painted = _Timed(card(play_offset_ms=200_000, duration_ms=200_000), 0.0)
    # Elapsed is clamped into the running time, so every later tick renders the
    # identical screen; ticking on would hold the panel awake for the rest of
    # the track redrawing what cannot change.
    assert not sink._progressing()


def test_a_track_that_fits_the_partial_budget_keeps_the_configured_cadence() -> None:
    import time

    six_minutes_ms = 360_000
    sink = sink_with(FakeDisplay(), EinkConfig(min_progress_refresh_s=30))
    sink._current = _Timed(
        card(duration_ms=six_minutes_ms, play_offset_ms=0), time.monotonic()
    )

    assert sink._progress_interval() == pytest.approx(30, abs=0.5)


def test_a_long_track_stretches_its_ticks_to_fit_the_partial_budget() -> None:
    import time

    twenty_minutes_s = 1200
    sink = sink_with(FakeDisplay(), EinkConfig(min_progress_refresh_s=30))
    sink._current = _Timed(
        card(duration_ms=twenty_minutes_s * 1000, play_offset_ms=0), time.monotonic()
    )

    interval = sink._progress_interval()

    # The fixed cadence would spend the budget partway in and flash mid-track.
    assert interval > 30
    assert twenty_minutes_s / interval <= RefreshPolicy().max_partials


def test_ticks_re_pace_around_partials_already_spent() -> None:
    import time

    twenty_minutes_ms = 1_200_000
    sink = sink_with(FakeDisplay(), EinkConfig(min_progress_refresh_s=30))
    sink._current = _Timed(
        card(duration_ms=twenty_minutes_ms, play_offset_ms=0), time.monotonic()
    )
    unspent = sink._progress_interval()

    sink._partials = RefreshPolicy().max_partials - 5

    assert sink._progress_interval() > unspent


# -- power management (per the panel manual) ----------------------------------


async def _wait(pred: Callable[[], bool], timeout: float = 5.0) -> bool:
    """Give the worker the loop until ``pred`` holds, or the timeout runs out.

    Polled with an await rather than a sleep: the worker is a task on this
    same loop, so blocking here is the one thing that guarantees it never
    gets to run.
    """
    import asyncio
    import time

    deadline = time.monotonic() + timeout
    while not pred() and time.monotonic() < deadline:
        await asyncio.sleep(0.02)
    return pred()


async def test_a_static_screen_sleeps_after_the_grace_period() -> None:
    display = FakeDisplay()
    sink = EinkSink(
        EinkConfig(), display=display, policy=RefreshPolicy(sleep_grace_s=0.05)
    )

    await sink.start()
    try:
        await sink.handle(status_event(TurntableState.IDLE))
        assert await _wait(lambda: display.slept >= 1)
    finally:
        await sink.stop()

    assert len(display.full) == 1  # drawn once, then slept to spare the panel


async def test_a_held_blank_is_not_dropped_by_the_worker() -> None:
    display = FakeDisplay()
    sink = EinkSink(
        EinkConfig(), display=display, policy=RefreshPolicy(end_of_side_hold_s=0.2)
    )

    await sink.start()
    try:
        await sink.handle(status_event(TurntableState.RUN_OUT_GROOVE))
        assert await _wait(lambda: len(display.full) == 1)
        await sink.handle(status_event(TurntableState.IDLE))
        # Nothing more arrives: the wake interval alone has to release the blank.
        assert await _wait(lambda: len(display.full) == 2)
    finally:
        await sink.stop()


async def test_a_side_ending_is_drawn_though_the_blank_follows_it_at_once() -> None:
    """One analysis step ends the side and ends playback: the needle was lifted
    into the run-out's confirmation window, so both events are dispatched
    before the worker has drawn either."""
    display = FakeDisplay()
    sink = EinkSink(EinkConfig(), display=display)

    await sink.start()
    try:
        await sink.handle(playing_event())
        await sink.handle(status_event(TurntableState.RUN_OUT_GROOVE))
        await sink.handle(status_event(TurntableState.IDLE))
        assert await _wait(lambda: sink._blanking is not None)
    finally:
        await sink.stop()

    assert painted(sink) == screen(TurntableState.RUN_OUT_GROOVE, playing_event())


async def test_a_blank_panel_at_startup_sleeps_after_the_grace() -> None:
    display = FakeDisplay()
    sink = EinkSink(
        EinkConfig(), display=display, policy=RefreshPolicy(sleep_grace_s=0.05)
    )

    await sink.start()
    try:
        # No event ever arrives (the turntable is idle from boot).
        assert await _wait(lambda: display.slept >= 1)
    finally:
        await sink.stop()

    assert display.full == []  # nothing drawn, but the idle panel isn't held on


async def test_playing_with_a_bar_keeps_the_panel_awake() -> None:
    import asyncio

    display = FakeDisplay()
    # A long interval so no tick fires mid-test, but > 0 so it counts as active.
    sink = EinkSink(EinkConfig(min_progress_refresh_s=3600), display=display)

    await sink.start()
    try:
        await sink.handle(playing_event())
        assert await _wait(lambda: len(display.full) >= 1)
        await asyncio.sleep(0.15)  # let the worker settle past the paint
    finally:
        await sink.stop()

    assert display.slept == 0  # stayed awake for the upcoming bar ticks


# -- teardown -----------------------------------------------------------------


async def test_stop_closes_the_display() -> None:
    display = FakeDisplay()
    sink = EinkSink(EinkConfig(), display=display)

    await sink.stop()

    assert display.closed


async def test_a_refresh_outlasting_the_grace_leaves_the_panel_unclosed() -> None:
    display = FakeDisplay()
    sink = EinkSink(EinkConfig(), display=display)
    sink._worker = asyncio.create_task(asyncio.sleep(60))

    await sink.stop(timeout=0.01)

    # Cancelling the wait abandons the refresh rather than stopping it, and
    # the closing flush drives the same panel: closing now would put a second
    # writer on the bus.
    assert not display.closed


async def test_missing_panel_disables_the_sink_without_crashing() -> None:
    sink = EinkSink(EinkConfig(driver="does-not-exist"))

    await sink.start()  # WaveshareDisplay.open returns None; no worker, no panel
    await sink.handle(playing_event())
    await sink.stop()

    assert sink._worker is None


# -- driver mapping -----------------------------------------------------------


class FakeEpd:
    width = 480
    height = 320
    cs_pin = 8
    # Five ten-byte transition rows then timing, shaped like the driver's own:
    # rows 0 and 3 (the held ones) carry a drive that has to be taken out.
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

    # Assigned by the tests that make one of the driver's calls fail; unset,
    # the call is recorded by __getattr__ like any other.
    init: Callable[..., Any]
    sleep: Callable[..., Any]

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def getbuffer(self, image: Image) -> bytearray:
        self.calls.append(("getbuffer", (image,)))
        return bytearray(self.width // 8 * self.height)  # sliceable, right size

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def record(*args: Any) -> Any:
            self.calls.append((name, args))
            return args[0] if args else None

        return record


class FakeEpdConfig:
    """The driver's hardware layer: the panel's sleep closes the SPI device
    through it, and only ``module_init`` opens one."""

    def __init__(self) -> None:
        self.opens = 0

    def module_init(self) -> int:
        self.opens += 1
        return 0


def waveshare(epd: Any, epdconfig: Any = None) -> WaveshareDisplay:
    return WaveshareDisplay(epd, epdconfig or FakeEpdConfig())


def _raising(error: Exception) -> Callable[..., Any]:
    def fail(*args: Any) -> Any:
        raise error

    return fail


def panel_image(epd: Any, *, gray: bool = False) -> Image:
    """A frame the size of the panel: bilevel, or carrying a midtone."""
    from PIL import Image

    image = Image.new("L" if gray else "1", (epd.width, epd.height), 255 if gray else 1)
    if gray:
        image.paste(170, (0, 0, epd.width, 8))  # a midtone forces the 4-gray path
    return image


def driver_calls(epd: Any) -> list[str]:
    """The driver's own calls, without the register writes made around them."""
    return [name for name, _ in epd.calls if name not in ("send_command", "send_data")]


def test_waveshare_full_refresh_sets_a_base_and_arms_partial() -> None:
    epd = FakeEpd()
    display = waveshare(epd)

    display.render_full(panel_image(epd))
    names = driver_calls(epd)

    # A fresh panel is already clean (open() cleared it), so no extra Clear.
    assert names == ["init", "display_Base", "init_Part"]
    assert display._partial_armed


def test_waveshare_full_refresh_takes_the_gray_waveform_only_for_a_midtone() -> None:
    epd = FakeEpd()
    display = waveshare(epd)

    display.render_full(panel_image(epd, gray=True))
    names = [c[0] for c in epd.calls]

    assert "init_4GRAY" in names and "TurnOnDisplay_4GRAY" in names
    assert "display_Base" not in names  # that is the bilevel waveform's entry
    assert "init_Part" in names  # partials are re-armed, not given up
    assert display._partial_armed


def test_every_init_leaves_the_border_held_at_paper() -> None:
    """Each init sets its own border behaviour, and none of them settle on
    white: left alone the margin flashes on a bilevel frame, goes solid on a
    gray one, and drifts across a run of partials."""
    epd = FakeEpd()
    display = waveshare(epd)

    for draw in (
        lambda: display.render_full(panel_image(epd)),
        lambda: display.render_full(panel_image(epd, gray=True)),
        display.clear,
    ):
        epd.calls.clear()
        draw()
        inits = [i for i, (name, _) in enumerate(epd.calls) if name.startswith("init")]
        assert inits
        for i in inits:
            assert epd.calls[i + 1] == ("send_command", (0x3C,))
            assert epd.calls[i + 2] == ("send_data", (_BORDER_WHITE,))


def test_a_gray_refresh_leaves_the_banks_describing_the_whole_panel() -> None:
    """A partial update drives the whole panel, not the rows it addresses, so
    every pixel's banks must agree with what it is showing — not just the bar's.
    Left in the 4-gray polarity, paper reads as black holding black and the
    picture creeps into its own negative as the bar ticks."""
    epd = FakeEpd()
    display = waveshare(epd)
    image = panel_image(epd, gray=True)

    display.render_full(image)
    after = epd.calls[[c[0] for c in epd.calls].index("init_Part") :]
    names = [c[0] for c in after]

    assert names.count("send_data2") == 2  # the frame, into 0x24 and 0x26
    assert ("send_command", (0x24,)) in after and ("send_command", (0x26,)) in after
    # RAM only: nothing activates a display update, so the panel keeps its grays.
    assert "TurnOnDisplay_Part" not in names and ("send_command", (0x20,)) not in after
    whole = epd.height * (epd.width // 8)
    assert all(len(c[1][0]) == whole for c in after if c[0] == "send_data2")
    # And what is written is the bilevel polarity: a set bit is paper.
    panel_levels = _levels(image, epd.width, epd.height)
    assert panel_levels is not None
    flattened = _pack_mono(panel_levels)
    assert all(bytes(c[1][0]) == flattened for c in after if c[0] == "send_data2")


def test_a_gray_refresh_stops_the_partial_waveform_driving_held_pixels() -> None:
    """Flattening the banks makes every gray count as unchanged, which only
    preserves it if unchanged means undriven. Stock it doesn't: black-holds-black
    carries a real drive, so a held midtone is taken the rest of the way to the
    pole and the frame flattens to match its own bookkeeping on the first tick."""
    epd = FakeEpd()

    waveshare(epd).render_full(panel_image(epd, gray=True))
    loaded = [c[1][0] for c in epd.calls if c[0] == "Lut"]

    assert len(loaded) == 1  # after init_Part, replacing the stock waveform
    lut = loaded[0]
    for row in _LUT_HELD_ROWS:
        assert set(lut[row * _LUT_ROW : (row + 1) * _LUT_ROW]) == {0x00}
    # The bar's own growth is a different transition and must survive untouched.
    assert (
        lut[2 * _LUT_ROW : 3 * _LUT_ROW]
        == FakeEpd.Lut_Partial[2 * _LUT_ROW : 3 * _LUT_ROW]
    )
    assert lut[5 * _LUT_ROW :] == FakeEpd.Lut_Partial[5 * _LUT_ROW :]  # timing


def test_the_bilevel_path_keeps_the_stock_waveform() -> None:
    """Nothing is held at a midtone there, so the drive is invisible — and it is
    what keeps a held black solid over a run of partials."""
    epd = FakeEpd()

    waveshare(epd).render_full(panel_image(epd))

    assert not [c for c in epd.calls if c[0] == "Lut"]


def test_waveshare_full_refresh_clears_once_when_waking_from_sleep() -> None:
    epd = FakeEpd()
    display = waveshare(epd)

    display.sleep()
    epd.calls.clear()
    display.render_full(panel_image(epd))
    names = driver_calls(epd)

    assert names == ["init", "Clear", "display_Base", "init_Part"]


def test_waveshare_partial_refresh_addresses_rows_with_the_full_high_byte() -> None:
    # A strip starting at row 530 (>= 512) exposes the driver's `& 0x01` bug:
    # its high byte must be sent whole (0x02), not masked to 0.
    epd = FakeEpd()
    display = waveshare(epd)
    display._partial_armed = True

    display.render_partial(panel_image(epd), Strip(530, 564))
    calls = epd.calls

    # 0x45 (RAM Y start/end): start low=530&0xff=18, start high=530>>8=2.
    y_window = calls[calls.index(("send_command", (0x45,))) + 1 :][:4]
    assert y_window == [
        ("send_data", (18,)),
        ("send_data", (2,)),
        ("send_data", (563 & 0xFF,)),
        ("send_data", (563 >> 8,)),
    ]
    # The strip's rows go to the new-image bank (0x24), then a partial refresh.
    names = [c[0] for c in calls]
    assert names.index("send_data2") > names.index("send_command")
    assert names[-1] == "TurnOnDisplay_Part"


def test_waveshare_partial_refresh_falls_back_to_full_when_unarmed() -> None:
    epd = FakeEpd()
    display = waveshare(epd)  # _partial_armed is False

    display.render_partial(panel_image(epd), Strip(530, 564))
    names = [c[0] for c in epd.calls]

    assert "display_Base" in names  # a full refresh, not a partial one
    assert "TurnOnDisplay_Part" not in names


def test_waveshare_close_cycles_black_and_white_then_sleeps() -> None:
    epd = FakeEpd()

    waveshare(epd).close()
    names = [c[0] for c in epd.calls]

    # Several black (display) / white (Clear) flushes reset the particles so no
    # ghost develops on the unpowered panel, ending on white, then deep sleep.
    assert names.count("display") == _CLEAR_CYCLES
    assert names.count("Clear") == _CLEAR_CYCLES
    assert names.index("display") < names.index("Clear") < names.index("sleep")
    assert names[-1] == "sleep"


def test_a_flush_that_fails_still_sleeps_the_panel(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    # Half-flushed, the panel is left powered in the manual's damaging high
    # voltage state, with the chip select feeding it. Losing the blank screen
    # it was being flushed to is the smaller price.
    epd = FakeEpd()
    epd.init = _raising(OSError(9, "Bad file descriptor"))

    waveshare(epd).close()

    assert "sleep" in [c[0] for c in epd.calls]
    assert driven_pins == [(8, ("op", "dl"))]


# -- chip select parking ------------------------------------------------------


@pytest.fixture
def driven_pins(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[int, tuple[str, ...]]]:
    """Records every way the chip select is set."""
    settings: list[tuple[int, tuple[str, ...]]] = []

    def fake_set(pin: int, *options: str) -> bool:
        settings.append((pin, options))
        return True

    monkeypatch.setattr("record_keeper.notify.eink.display._set_pin", fake_set)
    return settings


def test_sleeping_parks_the_chip_select_low(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    # Left driven high, it back-feeds the powered-down panel through the pin's
    # protection diode and the image drifts to gray.
    waveshare(FakeEpd()).sleep()

    assert driven_pins == [(8, ("op", "dl"))]


def test_closing_parks_the_chip_select_low(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    waveshare(FakeEpd()).close()

    assert driven_pins == [(8, ("op", "dl"))]


def test_refreshing_gives_the_chip_select_back_to_the_spi_controller(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    # Driving it high would leave it an ordinary output, which the controller
    # cannot assert through: every command after the sleep would go unheard.
    display = waveshare(epd := FakeEpd())

    display.sleep()
    display.render_full(panel_image(epd))

    assert driven_pins == [(8, ("op", "dl")), (8, ("a0",))]


def test_the_chip_select_is_parked_once_per_sleep(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    display = waveshare(FakeEpd())

    display.sleep()
    display.sleep()

    assert driven_pins == [(8, ("op", "dl"))]


def test_an_awake_panel_does_not_touch_the_chip_select(
    driven_pins: list[tuple[int, tuple[str, ...]]],
) -> None:
    waveshare(epd := FakeEpd()).render_full(panel_image(epd))

    assert driven_pins == []


def test_parking_is_skipped_when_no_pin_tool_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_tool(pin: int, *options: str) -> bool:
        return False

    monkeypatch.setattr("record_keeper.notify.eink.display._set_pin", no_tool)
    display = waveshare(epd := FakeEpd())

    display.sleep()
    display.render_full(panel_image(epd))  # must still refresh, not crash

    assert display._cs_pin is None


# -- the SPI device -----------------------------------------------------------


def test_waking_reopens_the_spi_device_before_the_first_command() -> None:
    # The panel's sleep closes it (the driver's module_exit) and no later
    # init() opens it again; unhandled, every command after a sleep fails on
    # the closed descriptor and the panel stays frozen for the rest of the run.
    display = waveshare(epd := FakeEpd(), config := FakeEpdConfig())

    display.sleep()
    epd.calls.clear()
    display.render_full(panel_image(epd))

    assert config.opens == 1


def test_an_awake_panel_is_not_reopened() -> None:
    display = waveshare(epd := FakeEpd(), config := FakeEpdConfig())

    display.render_full(panel_image(epd))
    display.render_full(panel_image(epd))

    assert config.opens == 0


def test_a_sleep_that_failed_still_leaves_the_bus_to_be_reopened() -> None:
    # A sleep raising part-way is most likely a bus that has already gone.
    epd = FakeEpd()
    epd.sleep = _raising(OSError(9, "Bad file descriptor"))
    display = waveshare(epd, config := FakeEpdConfig())

    display.sleep()
    display.render_full(panel_image(epd))

    assert config.opens == 1
