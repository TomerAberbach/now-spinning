from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .icons import ICON_RECORD, paste_icon
from .panel import Strip
from .screen import CardScreen, TrackProgress
from .typeset import MONO, MONO_BOLD, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

# Fractions of the panel's height.
_MARK_R = 0.045
_BAR_HALF = 0.011

# A tenth off at each step. The smallest stays above ALBUM_SIZES[0], so a
# title never sets smaller than its own album.
TITLE_SIZES = (0.155, 0.140, 0.126, 0.113, 0.102, 0.092, 0.082)

# Disjoint scales, title above album above artist, so fitting never reorders them.
ARTIST_SIZES = (0.045, 0.040, 0.035)
ALBUM_SIZES = (0.066, 0.058, 0.050)
NEXT_SIZES = (0.058, 0.051, 0.045)

ARTIST_TRACKING = 0.1  # of the font size

PAIR_MAX_LINES = 2


def draw_card(
    t: Typesetter, image: Image, draw: ImageDraw, card: CardScreen
) -> Strip | None:
    W, H = t.width, t.height
    m = t.margin

    rule_y = _draw_header(t, image, draw, card, m)

    strip = None
    baseline = H - t.sp(4)
    next_font = t.font(SERIF_TEXT, NEXT_SIZES[0])
    bottom = baseline - t.text_h(next_font) - t.sp(1)
    _draw_up_next(t, draw, card.next_track, m, W - m, baseline)
    if card.progress is not None:
        progress = _draw_progress(t, draw, card.progress, m, W - m, bottom)
        strip = progress.strip
        info_bottom = progress.top - t.sp(2)
    else:
        info_bottom = bottom - t.sp(2)

    info_top = rule_y + t.sp(2)
    _draw_info_block(t, draw, card, m, W - m, info_top, info_bottom)
    return strip


def _draw_header(
    t: Typesetter, image: Image, draw: ImageDraw, card: CardScreen, m: int
) -> int:
    W, H = t.width, t.height
    header_font = t.font(MONO, 0.038)
    header_y = t.sp(8)
    disc_r = round(H * _MARK_R)
    disc_cy = round(header_y + t.band_center(header_font, "H"))
    paste_icon(image, ICON_RECORD, W - m - disc_r, disc_cy, disc_r * 2)
    t.tracked(draw, (m, header_y), header_text(card), header_font, 4)
    rule_y = max(header_y + t.text_h(header_font), disc_cy + disc_r) + t.sp(2)
    draw.line([m, rule_y, W - m, rule_y], fill=0, width=2)
    return rule_y


def header_text(card: CardScreen) -> str:
    parts = [f"SIDE {card.side}"] if card.side else []
    if card.number:
        parts.append(f"TRACK {card.number}")
    return " · ".join(parts)


def _draw_info_block(
    t: Typesetter,
    draw: ImageDraw,
    card: CardScreen,
    left: int,
    right: int,
    top: int,
    bottom: int,
) -> None:
    max_w = right - left
    title_gap = t.sp(3)
    pair_gap = t.sp(1)

    artist, album = _fit_pair(t, draw, card, max_w)
    below = 0
    if artist:
        below += title_gap + t.block_h(artist.lines, artist.font)
    if album:
        below += (pair_gap if artist else title_gap) + t.block_h(
            album.lines, album.font
        )

    lines, title_font = t.fit_title(
        draw, card.title, SERIF_DISPLAY, TITLE_SIZES, max_w, (bottom - top) - below
    )
    title_h = t.h_to_descender(lines, title_font)
    y = top + max(0, (bottom - top - (title_h + below)) // 2)
    _draw_block(t, draw, _Fitted(lines, title_font, 0), left, y)
    y += title_h
    if artist:
        y += title_gap
        _draw_block(t, draw, artist, left, y)
        y += t.block_h(artist.lines, artist.font)
    if album:
        y += pair_gap if artist else title_gap
        _draw_block(t, draw, album, left, y)


class _Fitted(NamedTuple):
    lines: list[str]
    font: FreeTypeFont
    spacing: float


def _fit_pair(
    t: Typesetter, draw: ImageDraw, card: CardScreen, max_w: float
) -> tuple[_Fitted | None, _Fitted | None]:
    artist = album = None
    if card.artist:
        artist = _Fitted(
            *t.fit_line(
                draw,
                card.artist.upper(),
                MONO_BOLD,
                ARTIST_SIZES,
                max_w,
                ARTIST_TRACKING,
                PAIR_MAX_LINES,
            )
        )
    if card.album:
        album = _Fitted(
            *t.fit_line(
                draw,
                card.album,
                SERIF_TEXT,
                ALBUM_SIZES,
                max_w,
                max_lines=PAIR_MAX_LINES,
            )
        )
    return artist, album


def _draw_block(
    t: Typesetter, draw: ImageDraw, block: _Fitted, left: int, y: int
) -> None:
    line_h = t.line_height(block.font)
    for i, line in enumerate(block.lines):
        at = (left, y + i * line_h)
        if block.spacing:
            t.tracked(draw, at, line, block.font, block.spacing)
        else:
            draw.text(at, line, font=block.font, fill=0)


class _ProgressBox(NamedTuple):
    strip: Strip
    top: int


def _draw_progress(
    t: Typesetter,
    draw: ImageDraw,
    progress: TrackProgress,
    left: int,
    right: int,
    bottom: int,
) -> _ProgressBox:
    line_y = bottom - t.sp(2)
    half = round(t.height * _BAR_HALF)
    draw.rectangle([left, line_y - half, right, line_y + half], outline=0, width=2)
    filled = round((right - left) * progress.fraction)
    if filled > 0:
        draw.rectangle([left, line_y - half, left + filled, line_y + half], fill=0)
    dur_font = t.font(MONO, 0.038)
    duration = progress.shown_duration
    dur_w = draw.textlength(duration, font=dur_font)
    dur_h = t.text_h(dur_font)
    # Above the strip rather than beside the bar: a partial write is one bit
    # deep, and a numeral inside the strip would lose its antialiasing.
    dur_y = line_y - half - t.sp(2) - dur_h
    draw.text((right - dur_w, dur_y), duration, font=dur_font, fill=0)
    # Narrower than the gap holding the time off the bar, or the numeral lands
    # in the strip.
    pad = t.sp(1)
    return _ProgressBox(Strip(line_y - half - pad, line_y + half + pad), dur_y)


def _draw_up_next(
    t: Typesetter,
    draw: ImageDraw,
    next_track: str | None,
    left: int,
    right: int,
    bottom: int,
) -> None:
    label_font = t.font(MONO, 0.035)
    label_w = t.tracked_w(draw, "UP NEXT", label_font, 4)
    text = "End of side" if next_track is None else next_track
    (text,), next_font, _ = t.fit_line(
        draw,
        text,
        SERIF_TEXT,
        NEXT_SIZES,
        right - left - round(label_w) - t.sp(3),
    )
    title_y = bottom - t.text_h(next_font)
    t.tracked(
        draw,
        (left, t.caps_beside(title_y, label_font, next_font)),
        "UP NEXT",
        label_font,
        4,
    )
    draw.text(
        (left + round(label_w) + t.sp(3), title_y),
        text,
        font=next_font,
        fill=0,
    )
