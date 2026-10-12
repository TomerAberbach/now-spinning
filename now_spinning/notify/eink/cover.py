"""The cover screen: the suggested record's front cover, beside its title and
artist, so the sleeve is what to look for on the shelf."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .dither import diffused
from .screen import CoverScreen, RecordLine
from .status import NEXT_TAG, TAG_SIZE, TAG_TRACKING
from .typeset import MONO, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from pathlib import Path

    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_cover(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    cover_screen: CoverScreen,
    *,
    grayscale: bool,
) -> None:
    layout = _layout(typesetter)
    _draw_cover_image(image, cover_screen.cover, layout, grayscale=grayscale)
    _draw_record(typesetter, draw, cover_screen.suggestion_line, layout)


def _draw_cover_image(
    image: Image, cover: Path, layout: _Layout, *, grayscale: bool
) -> None:
    from PIL import Image, ImageOps

    with Image.open(cover) as cover_image:
        # A JPEG decodes at the smallest scale still covering the square.
        cover_image.draft("L", (layout.side, layout.side))
        # Contained rather than cropped: a sleeve is square, and a scan that
        # is not keeps its edges.
        fitted_image = ImageOps.contain(
            ImageOps.autocontrast(cover_image.convert("L"), cutoff=1),
            (layout.side, layout.side),
            Image.Resampling.LANCZOS,
        )
    cover_x = layout.cover_x + (layout.side - fitted_image.width) // 2
    cover_y = layout.cover_y + (layout.side - fitted_image.height) // 2
    image.paste(diffused(fitted_image, grayscale=grayscale), (cover_x, cover_y))


def _draw_record(
    typesetter: Typesetter, draw: ImageDraw, record_line: RecordLine, layout: _Layout
) -> None:
    """The tag, the title and the artist, centred as one block in the text's
    space."""
    text_x, room = layout.text_x, layout.room
    tag_font = typesetter.font(MONO, TAG_SIZE)
    title_lines, title_font, _ = typesetter.fit_line(
        draw,
        record_line.title,
        SERIF_DISPLAY,
        (TITLE_SIZE,),
        room,
        max_lines=TITLE_MAX_LINES,
    )
    artist_font = typesetter.font(SERIF_TEXT, ARTIST_SIZE)
    artist_lines = (
        typesetter.fit_line(
            draw,
            record_line.artist,
            SERIF_TEXT,
            (ARTIST_SIZE,),
            room,
            max_lines=ARTIST_MAX_LINES,
        )[0]
        if record_line.artist
        else []
    )
    gap = typesetter.sp(2)
    block_h = typesetter.text_h(tag_font) + gap
    block_h += typesetter.block_h(title_lines, title_font)
    if artist_lines:
        block_h += gap + typesetter.block_h(artist_lines, artist_font)
    y = layout.text_top + (typesetter.height - layout.text_top - block_h) // 2
    typesetter.tracked(draw, (text_x, y), NEXT_TAG, tag_font, TAG_TRACKING)
    y += typesetter.text_h(tag_font) + gap
    for n, line in enumerate(title_lines):
        line_y = y + n * typesetter.line_height(title_font)
        draw.text((text_x, line_y), line, font=title_font, fill=0)
    y += typesetter.block_h(title_lines, title_font) + gap
    for n, line in enumerate(artist_lines):
        line_y = y + n * typesetter.line_height(artist_font)
        draw.text((text_x, line_y), line, font=artist_font, fill=0)


class _Layout(NamedTuple):
    side: int
    """The square the cover is contained in."""
    cover_x: int
    cover_y: int
    text_x: int
    text_top: int
    """The text is centred between here and the bottom edge."""
    room: int


def _layout(typesetter: Typesetter) -> _Layout:
    """The text beside the cover on a landscape panel, and under it on a
    portrait one, where beside it would leave the text no width. Narrower
    margins than the other screens', which would leave the text too little
    room."""
    W, H = typesetter.width, typesetter.height
    gap = typesetter.sp(MARGIN_STEP)
    if W >= H:
        side = round(H * COVER_SIDE)
        text_x = gap + side + gap
        return _Layout(side, gap, (H - side) // 2, text_x, 0, W - gap - text_x)
    side = min(W - 2 * gap, round(H * STACKED_COVER_SIDE))
    return _Layout(side, (W - side) // 2, gap, gap, gap + side + gap, W - 2 * gap)


TITLE_MAX_LINES = 6
"""The column beside the cover is narrow, so a title runs longer than on the status
screen."""

ARTIST_MAX_LINES = 2

MARGIN_STEP = 5
"""The distance between the cover, the text and the panel's edges, as a spacing
step."""

COVER_SIDE = 0.78
"""A fraction of the panel's height."""

STACKED_COVER_SIDE = 0.55
"""A fraction of a portrait panel's height, leaving the rest for the text under it."""

TITLE_SIZE = 0.062
ARTIST_SIZE = 0.046
