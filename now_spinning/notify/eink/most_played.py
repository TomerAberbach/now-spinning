"""The most played screen: the records played most this month, a row each
with its rank, title, artist and plays."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .dither import ordered
from .screen import MostPlayedRow, MostPlayedScreen
from .status import TEXT_SIZE, draw_headings
from .typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_most_played(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    most_played_screen: MostPlayedScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, and the rows down what they
    leave: the rank, the title over the artist, and a bar as long as the
    plays against the most, with the count after it."""
    fonts = _Fonts(
        rank=typesetter.font(SERIF_DISPLAY, RANK_SIZE),
        title=typesetter.font(SERIF_TEXT, TEXT_SIZE),
        artist=typesetter.font(SERIF_TEXT, ARTIST_SIZE),
    )
    top = draw_headings(
        typesetter, draw, most_played_screen.heading, most_played_screen.subheading
    ) + typesetter.sp(3)
    rows = most_played_screen.rows
    layout = _Layout.of(typesetter, draw, fonts, top, len(rows))
    most = max(row.plays for row in rows)
    bars = [max(_MIN_BAR_W, round(layout.bar_room * row.plays / most)) for row in rows]
    image.paste(
        ordered(_bars_image(typesetter, layout, fonts, bars), grayscale=grayscale),
        (layout.bar_x, layout.top),
    )
    for at, (row, bar_w) in enumerate(zip(rows, bars, strict=True)):
        middle = layout.middle(at)
        _draw_middled(
            typesetter, draw, str(at + 1), fonts.rank, typesetter.margin, middle
        )
        _draw_titles(typesetter, draw, fonts, row, layout, middle)
        count_x = layout.bar_x + bar_w + typesetter.sp(1)
        _draw_middled(typesetter, draw, str(row.plays), fonts.title, count_x, middle)


RANK_SIZE = 0.07
ARTIST_SIZE = 0.036

MIN_ROWS = 4
"""Rows are spaced as for this many at least, so a month of one record is not
spread down the panel. Fewer rows are centered in the room."""

BAR_SHARE = 0.36
"""Of the width, for the bars and their counts."""

BAR_HEIGHT = 0.6
"""Of the title's height."""

BAR = 85
"""The panel's dark gray."""

_MIN_BAR_W = 2


class _Fonts(NamedTuple):
    rank: FreeTypeFont
    title: FreeTypeFont
    artist: FreeTypeFont


class _Layout(NamedTuple):
    top: int
    row_h: int
    text_x: int
    text_w: int
    bar_x: int
    bar_room: int

    @classmethod
    def of(
        cls,
        typesetter: Typesetter,
        draw: ImageDraw,
        fonts: _Fonts,
        top: int,
        rows: int,
    ) -> _Layout:
        bottom = typesetter.height - typesetter.sp(4)
        row_h = (bottom - top) // max(rows, MIN_ROWS)
        right = typesetter.margin + typesetter.inner_w
        text_x = (
            typesetter.margin
            + round(draw.textlength("0", font=fonts.rank))
            + typesetter.sp(2)
        )
        bar_x = right - round(typesetter.inner_w * BAR_SHARE)
        count_w = round(draw.textlength("00", font=fonts.title)) + typesetter.sp(1)
        return cls(
            top=top + (bottom - top - row_h * rows) // 2,
            row_h=row_h,
            text_x=text_x,
            text_w=bar_x - typesetter.sp(3) - text_x,
            bar_x=bar_x,
            bar_room=right - count_w - bar_x,
        )

    def middle(self, at: int) -> int:
        return self.top + self.row_h * at + self.row_h // 2


def _bars_image(
    typesetter: Typesetter, layout: _Layout, fonts: _Fonts, bars: list[int]
) -> Image:
    """The bars in gray on a sheet of their own to be dithered, so the type
    beside them keeps its antialiasing."""
    from PIL import Image, ImageDraw

    bars_image = Image.new("L", (layout.bar_room, layout.row_h * len(bars)), 255)
    bars_draw = ImageDraw.Draw(bars_image)
    half = round(typesetter.text_h(fonts.title) * BAR_HEIGHT) // 2
    for at, bar_w in enumerate(bars):
        middle = layout.middle(at) - layout.top
        bars_draw.rectangle((0, middle - half, bar_w - 1, middle + half), fill=BAR)
    return bars_image


def _draw_titles(
    typesetter: Typesetter,
    draw: ImageDraw,
    fonts: _Fonts,
    row: MostPlayedRow,
    layout: _Layout,
    middle: int,
) -> None:
    """The title over the artist, centered together on ``middle``, each cut
    to the room left of the bars."""
    title_h = typesetter.line_height(fonts.title)
    gap = round(typesetter.sp(1) * 0.75)
    artist_h = typesetter.line_height(fonts.artist)
    y = middle - (title_h + gap + artist_h) // 2
    for text, font, line_h in (
        (row.title, fonts.title, title_h + gap),
        (row.artist, fonts.artist, artist_h),
    ):
        fitted = (
            text
            if draw.textlength(text, font=font) <= layout.text_w
            else typesetter.truncate(draw, text, font, layout.text_w)
        )
        draw.text((layout.text_x, y), fitted, font=font, fill=0)
        y += line_h


def _draw_middled(
    typesetter: Typesetter,
    draw: ImageDraw,
    text: str,
    font: FreeTypeFont,
    x: int,
    middle: int,
) -> None:
    """``text`` with its figures centered on ``middle``."""
    draw.text((x, middle - typesetter.band_center(font, "0")), text, font=font, fill=0)
