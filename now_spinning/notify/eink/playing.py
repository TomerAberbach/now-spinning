"""The now-playing card: header, title block, progress bar, and what's next."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .display import Strip
from .icons import ICON_RECORD, paste_icon
from .screen import Card, Progress
from .typeset import MONO, MONO_BOLD, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

_MARK_R = 0.045  # radius of the record mark in the header
_BAR_HALF = 0.011  # half-height of the progress bar

# Sizes the title steps down through until it fits, largest first: a tenth off
# at every step. A scale rather than a fitted size, so titles across a session
# share a few deliberate sizes instead of each ending up on its own; a tenth
# is the coarsest step that still puts a stepped-down title near the full width
# of its column rather than short of it. The smallest stays above the album
# line below it (0.066): a title set smaller than its own album inverts the
# hierarchy, and by then a couple of elided words cost less than that.
TITLE_SIZES = (0.155, 0.140, 0.126, 0.113, 0.102, 0.092, 0.082)

# The single-line fields step down their own short scales, largest first, and
# are elided only past the smallest size. Each scale's smallest stays clear of
# the line under it in the hierarchy, so shrinking to fit never reorders the three.
ARTIST_SIZES = (0.045, 0.040, 0.035)
ALBUM_SIZES = (0.066, 0.058, 0.050)
NEXT_SIZES = (0.058, 0.051, 0.045)

# The artist's letter-spacing, as a fraction of its size, so a stepped-down
# artist keeps the same texture rather than looking more loosely spaced as it
# shrinks.
ARTIST_TRACKING = 0.1

# Artist and album wrap once the whole scale has been tried on one line. A
# second line is room taken from the title, so they get no more than the two.
PAIR_MAX_LINES = 2


def draw_card(t: Typesetter, image: Image, draw: ImageDraw, card: Card) -> Strip | None:
    W, H = t.width, t.height
    m = t.margin

    rule_y = _draw_header(t, image, draw, card, m)

    # Bottom stack first, so the title block knows how much room is left and
    # can shrink to fit instead of overrunning it. The up-next row's space is
    # always reserved so the bar keeps a stable position with or without one.
    strip = None
    baseline = H - t.sp(4)
    next_font = t.font(SERIF_TEXT, NEXT_SIZES[0])
    bottom = baseline - t.text_h(next_font) - t.sp(1)
    _draw_up_next(t, draw, card.up_next, m, W - m, baseline)
    if card.progress is not None:
        progress = _draw_progress(t, draw, card.progress, m, W - m, bottom)
        strip = progress.strip
        info_bottom = progress.top - t.sp(2)  # clear of the running time
    else:
        info_bottom = bottom - t.sp(2)

    info_top = rule_y + t.sp(2)
    _draw_info_block(t, draw, card, m, W - m, info_top, info_bottom)
    return strip


def _draw_header(
    t: Typesetter, image: Image, draw: ImageDraw, card: Card, m: int
) -> int:
    """Draw "SIDE A · TRACK 2", a small record mark, and the rule under both;
    return the rule's y."""
    W, H = t.width, t.height
    header_font = t.font(MONO, 0.038)
    header_y = t.sp(8)
    # The mark sits on the header text's optical center, not a fixed y, and
    # is sized to leave a clear gap above the rule below it.
    disc_r = round(H * _MARK_R)
    disc_cy = round(header_y + t.band_center(header_font, "H"))
    paste_icon(image, ICON_RECORD, W - m - disc_r, disc_cy, disc_r * 2)
    t.tracked(draw, (m, header_y), header_text(card), header_font, 4)
    # Below whichever of the two runs lower — the mark is taller than the text.
    rule_y = max(header_y + t.text_h(header_font), disc_cy + disc_r) + t.sp(2)
    draw.line([m, rule_y, W - m, rule_y], fill=0, width=2)
    return rule_y


def header_text(card: Card) -> str:
    """Where on the record this track sits: "SIDE A · TRACK 2"."""
    parts = [f"SIDE {card.side}"] if card.side else []
    if card.number:
        parts.append(f"TRACK {card.number}")
    return " · ".join(parts)


def _draw_info_block(
    t: Typesetter,
    draw: ImageDraw,
    card: Card,
    left: int,
    right: int,
    top: int,
    bottom: int,
) -> None:
    """Title + artist + album, kept within ``[top, bottom]``.

    Artist and album are fitted first, each to one line; what they leave is
    the room the title's own font is then fitted to.

    The block is centered in that range rather than hung from the top: a
    one-line title would otherwise leave a fifth of the panel blank between
    the album and the progress bar.
    """
    max_w = right - left
    # Artist and album are one unit under the title: a wider gap above the
    # pair than between them is what makes the hierarchy read.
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
    """Text fitted to a width: its lines, their font, and their letter-spacing."""

    lines: list[str]
    font: FreeTypeFont
    spacing: float


def _fit_pair(
    t: Typesetter, draw: ImageDraw, card: Card, max_w: float
) -> tuple[_Fitted | None, _Fitted | None]:
    """Fit the artist and album to ``max_w``, each down its own size scale."""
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
    """Draw a fitted block's lines from ``y`` down, letter-spaced if it was
    fitted that way."""
    line_h = t.line_height(block.font)
    for i, line in enumerate(block.lines):
        at = (left, y + i * line_h)
        if block.spacing:
            t.tracked(draw, at, line, block.font, block.spacing)
        else:
            draw.text(at, line, font=block.font, fill=0)


class _ProgressBox(NamedTuple):
    """Where the progress block ended up: its refresh strip, and its top y."""

    strip: Strip
    top: int


def _draw_progress(
    t: Typesetter,
    draw: ImageDraw,
    progress: Progress,
    left: int,
    right: int,
    bottom: int,
) -> _ProgressBox:
    """Draw the bar across the column, with the running time above its right end.

    The total sits above the bar rather than beside it because the strip is the
    one place a partial refresh writes, and a partial write is one bit deep:
    anything inside it is drawn without antialiasing. A bar is rectangles and
    loses nothing that way, but a numeral has curves, and set beside the bar it
    was the one piece of text on the card rendered coarser than the rest. Above
    the strip it is ordinary text again, and the bar gets the whole width.
    """
    line_y = bottom - t.sp(2)
    half = round(t.height * _BAR_HALF)
    # An outlined track, not a rule: at offset 0 a bare rule with a short
    # stub on it reads as an artifact, where an empty box reads as a bar
    # waiting to fill. The outline is static, so partial refreshes of the
    # strip only ever grow the fill inside it.
    draw.rectangle([left, line_y - half, right, line_y + half], outline=0, width=2)
    filled = round((right - left) * progress.fraction)
    if filled > 0:
        draw.rectangle([left, line_y - half, left + filled, line_y + half], fill=0)
    # Right-aligned over the bar's far end, where the bar is heading.
    dur_font = t.font(MONO, 0.038)
    duration = progress.shown_duration
    dur_w = draw.textlength(duration, font=dur_font)
    dur_h = t.text_h(dur_font)
    dur_y = line_y - half - t.sp(2) - dur_h
    draw.text((right - dur_w, dur_y), duration, font=dur_font, fill=0)
    # The strip is thin and hugs the bar alone. Its padding is
    # a step narrower than the gap holding the time off the bar, so the strip
    # closes below the numeral however that numeral is measured. The bar just
    # grows, so refreshing this strip never fights a black->white transition.
    pad = t.sp(1)
    return _ProgressBox(Strip(line_y - half - pad, line_y + half + pad), dur_y)


def _draw_up_next(
    t: Typesetter,
    draw: ImageDraw,
    up_next: str | None,
    left: int,
    right: int,
    bottom: int,
) -> None:
    """Draw what follows this track, anchored at ``bottom``.

    ``up_next`` is None when this side ends here, and the row then says so: an
    empty reserved slot reads as a missing line rather than as "nothing
    follows".
    """
    label_font = t.font(MONO, 0.035)
    label_w = t.tracked_w(draw, "UP NEXT", label_font, 4)
    # No side/track number: the next track is on this side unless the side
    # is ending, and that case says so outright.
    text = "End of side" if up_next is None else up_next
    # One line only: this row sits in fixed space under the progress bar.
    (text,), next_font, _ = t.fit_line(
        draw,
        text,
        SERIF_TEXT,
        NEXT_SIZES,
        right - left - round(label_w) - t.sp(3),
    )
    # Anchored at the bottom, so a stepped-down size sits on the same
    # baseline and leaves the bar above it where it was.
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
