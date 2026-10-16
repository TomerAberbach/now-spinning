from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..draw.icons import ICON_RECORD, paste_icon
from ..draw.typeset import MONO, MONO_BOLD, SERIF_DISPLAY, SERIF_TEXT, Typesetter
from ..panel import Strip
from ..screen import CardScreen, TrackProgress

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_card(
    typesetter: Typesetter, image: Image, draw: ImageDraw, card_screen: CardScreen
) -> Strip | None:
    W, H = typesetter.width, typesetter.height
    margin = typesetter.margin

    rule_y = _draw_header(typesetter, image, draw, card_screen, margin)

    strip = None
    baseline = H - typesetter.sp(4)
    next_font = typesetter.font(SERIF_TEXT, NEXT_SIZES[0])
    bottom = baseline - typesetter.text_h(next_font) - typesetter.sp(1)
    _draw_next_track(
        typesetter, draw, card_screen.next_track, margin, W - margin, baseline
    )
    if card_screen.progress is not None:
        progress_box = _draw_progress(
            typesetter,
            draw,
            card_screen.progress,
            margin,
            margin + typesetter.inner_w,
            bottom,
        )
        strip = progress_box.strip
        info_bottom = progress_box.top - typesetter.sp(2)
    else:
        info_bottom = bottom - typesetter.sp(2)

    info_top = rule_y + typesetter.sp(2)
    _draw_info_block(
        typesetter, draw, card_screen, margin, W - margin, info_top, info_bottom
    )
    return strip


def _draw_header(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    card_screen: CardScreen,
    margin: int,
) -> int:
    W, H = typesetter.width, typesetter.height
    header_font = typesetter.font(MONO, 0.038)
    header_y = typesetter.sp(8)
    record_r = round(H * _MARK_R)
    record_cy = round(header_y + typesetter.band_center(header_font, "H"))
    paste_icon(image, ICON_RECORD, W - margin - record_r, record_cy, record_r * 2)
    typesetter.tracked(
        draw, (margin, header_y), header_text(card_screen), header_font, 4
    )
    rule_y = max(
        header_y + typesetter.text_h(header_font), record_cy + record_r
    ) + typesetter.sp(2)
    draw.line([margin, rule_y, W - margin, rule_y], fill=0, width=2)
    return rule_y


_MARK_R = 0.045
"""A fraction of the panel's height."""


def header_text(card_screen: CardScreen) -> str:
    parts = [f"SIDE {card_screen.side}"] if card_screen.side else []
    if card_screen.number:
        parts.append(f"TRACK {card_screen.number}")
    return " · ".join(parts)


def _draw_next_track(
    typesetter: Typesetter,
    draw: ImageDraw,
    next_track: str | None,
    left: int,
    right: int,
    bottom: int,
) -> None:
    label_font = typesetter.font(MONO, 0.035)
    label_w = typesetter.tracked_w(draw, "UP NEXT", label_font, 4)
    text = "End of side" if next_track is None else next_track
    (text,), next_font, _ = typesetter.fit_line(
        draw,
        text,
        SERIF_TEXT,
        NEXT_SIZES,
        right - left - round(label_w) - typesetter.sp(3),
    )
    title_y = bottom - typesetter.text_h(next_font)
    typesetter.tracked(
        draw,
        (left, typesetter.caps_beside(title_y, label_font, next_font)),
        "UP NEXT",
        label_font,
        4,
    )
    draw.text(
        (left + round(label_w) + typesetter.sp(3), title_y),
        text,
        font=next_font,
        fill=0,
    )


NEXT_SIZES = (0.058, 0.051, 0.045)


class _ProgressBox(NamedTuple):
    strip: Strip
    top: int


def _draw_progress(
    typesetter: Typesetter,
    draw: ImageDraw,
    progress: TrackProgress,
    left: int,
    right: int,
    bottom: int,
) -> _ProgressBox:
    line_y = bottom - typesetter.sp(2)
    half = round(typesetter.height * _BAR_HALF)
    draw.rectangle([left, line_y - half, right, line_y + half], outline=0, width=2)
    filled = progress.filled(right - left)
    if filled > 0:
        draw.rectangle([left, line_y - half, left + filled, line_y + half], fill=0)
    dur_font = typesetter.font(MONO, 0.038)
    duration = progress.shown_duration
    dur_w = draw.textlength(duration, font=dur_font)
    dur_h = typesetter.text_h(dur_font)
    # Above the strip rather than beside the bar: a partial write is one bit
    # deep, and a numeral inside the strip would lose its antialiasing.
    dur_y = line_y - half - typesetter.sp(2) - dur_h
    draw.text((right - dur_w, dur_y), duration, font=dur_font, fill=0)
    # Narrower than the gap holding the time off the bar, or the numeral lands
    # in the strip.
    pad = typesetter.sp(1)
    return _ProgressBox(Strip(line_y - half - pad, line_y + half + pad), dur_y)


_BAR_HALF = 0.011


def _draw_info_block(
    typesetter: Typesetter,
    draw: ImageDraw,
    card_screen: CardScreen,
    left: int,
    right: int,
    top: int,
    bottom: int,
) -> None:
    max_w = right - left
    title_gap = typesetter.sp(3)
    pair_gap = typesetter.sp(1)

    artist_fitted, release_title_fitted = _fit_pair(
        typesetter, draw, card_screen, max_w
    )
    below = 0
    if artist_fitted:
        below += title_gap + typesetter.block_h(artist_fitted.lines, artist_fitted.font)
    if release_title_fitted:
        below += (pair_gap if artist_fitted else title_gap) + typesetter.block_h(
            release_title_fitted.lines, release_title_fitted.font
        )

    lines, title_font = typesetter.fit_title(
        draw,
        card_screen.title,
        SERIF_DISPLAY,
        TITLE_SIZES,
        max_w,
        (bottom - top) - below,
    )
    title_h = typesetter.h_to_descender(lines, title_font)
    y = top + max(0, (bottom - top - (title_h + below)) // 2)
    _draw_block(typesetter, draw, _Fitted(lines, title_font, 0), left, y)
    y += title_h
    if artist_fitted:
        y += title_gap
        _draw_block(typesetter, draw, artist_fitted, left, y)
        y += typesetter.block_h(artist_fitted.lines, artist_fitted.font)
    if release_title_fitted:
        y += pair_gap if artist_fitted else title_gap
        _draw_block(typesetter, draw, release_title_fitted, left, y)


class _Fitted(NamedTuple):
    lines: list[str]
    font: FreeTypeFont
    spacing: float


def _fit_pair(
    typesetter: Typesetter, draw: ImageDraw, card_screen: CardScreen, max_w: float
) -> tuple[_Fitted | None, _Fitted | None]:
    artist_fitted = release_title_fitted = None
    if card_screen.artist:
        artist_fitted = _Fitted(
            *typesetter.fit_line(
                draw,
                card_screen.artist.upper(),
                MONO_BOLD,
                ARTIST_SIZES,
                max_w,
                ARTIST_TRACKING,
                PAIR_MAX_LINES,
            )
        )
    if card_screen.release_title:
        release_title_fitted = _Fitted(
            *typesetter.fit_line(
                draw,
                card_screen.release_title,
                SERIF_TEXT,
                RELEASE_TITLE_SIZES,
                max_w,
                max_lines=PAIR_MAX_LINES,
            )
        )
    return artist_fitted, release_title_fitted


ARTIST_SIZES = (0.045, 0.040, 0.035)
"""Disjoint scales, the track title above the release title above the artist, so
fitting never reorders them."""

ARTIST_TRACKING = 0.1
"""A fraction of the font size."""

PAIR_MAX_LINES = 2
RELEASE_TITLE_SIZES = (0.066, 0.058, 0.050)

TITLE_SIZES = (0.155, 0.140, 0.126, 0.113, 0.102, 0.092, 0.082)
"""A tenth off at each step. The smallest stays above RELEASE_TITLE_SIZES[0], so a
track title never sets smaller than its release title."""


def _draw_block(
    typesetter: Typesetter, draw: ImageDraw, block: _Fitted, left: int, y: int
) -> None:
    line_h = typesetter.line_height(block.font)
    for i, line in enumerate(block.lines):
        at = (left, y + i * line_h)
        if block.spacing:
            typesetter.tracked(draw, at, line, block.font, block.spacing)
        else:
            draw.text(at, line, font=block.font, fill=0)
