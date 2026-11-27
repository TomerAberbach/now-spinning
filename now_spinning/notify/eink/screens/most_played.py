"""The most played screen: the records played most in the last 30 days, a
row each with its rank, title, artist and plays."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..draw.sheets import FillSheet
from ..draw.text import draw_beside
from ..draw.typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter
from ..panel import DARK_GRAY
from ..screen import MostPlayedRow, MostPlayedScreen
from .heading import draw_headings
from .scale import CAPTION_SIZE, TEXT_SIZE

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
        artist=typesetter.font(SERIF_TEXT, CAPTION_SIZE),
    )
    top = draw_headings(
        typesetter, draw, most_played_screen.heading, most_played_screen.subheading
    ) + typesetter.sp(3)
    rows = most_played_screen.rows
    layout = _Layout.of(typesetter, draw, fonts, top, len(rows))
    most = max(row.plays for row in rows)
    bars = [max(_MIN_BAR_W, round(layout.bar_room * row.plays / most)) for row in rows]
    _bar_sheet(typesetter, layout, fonts, bars).paste(
        image, (layout.bar_x, layout.top), grayscale=grayscale
    )
    for at, (row, bar_w) in enumerate(zip(rows, bars, strict=True)):
        middle = layout.middle(at)
        draw_beside(
            typesetter, draw, typesetter.margin, middle, str(at + 1), fonts.rank, "0"
        )
        _draw_titles(typesetter, draw, fonts, row, layout, middle)
        count_x = layout.bar_x + bar_w + typesetter.sp(1)
        draw_beside(typesetter, draw, count_x, middle, str(row.plays), fonts.title, "0")


RANK_SIZE = 0.07

MIN_ROWS = 4
"""Rows are spaced as for this many at least, so a single record is not
spread down the panel. Fewer rows are centered in the room."""

BAR_SHARE = 0.36
"""Of the width, for the bars and their counts."""

BAR_HEIGHT = 0.6
"""Of the title's height."""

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


def _bar_sheet(
    typesetter: Typesetter, layout: _Layout, fonts: _Fonts, bars: list[int]
) -> FillSheet:
    sheet = FillSheet.blank(layout.bar_room, layout.row_h * len(bars))
    half = round(typesetter.text_h(fonts.title) * BAR_HEIGHT) // 2
    for at, bar_w in enumerate(bars):
        middle = layout.middle(at) - layout.top
        sheet.rectangle((0, middle - half, bar_w - 1, middle + half), fill=DARK_GRAY)
    return sheet


def _draw_titles(
    typesetter: Typesetter,
    draw: ImageDraw,
    fonts: _Fonts,
    row: MostPlayedRow,
    layout: _Layout,
    middle: int,
) -> None:
    """The title over the artist, centered together on ``middle``, each cut
    to the room left of the bars. A row with no artist centers its title
    alone."""
    title_h = typesetter.line_height(fonts.title)
    texts = [(row.title, fonts.title, title_h)]
    if row.artist:
        texts[0] = (row.title, fonts.title, title_h + round(typesetter.sp(1) * 0.75))
        texts.append((row.artist, fonts.artist, typesetter.line_height(fonts.artist)))
    y = middle - sum(line_h for _, _, line_h in texts) // 2
    for text, font, line_h in texts:
        fitted = (
            text
            if draw.textlength(text, font=font) <= layout.text_w
            else typesetter.truncate(draw, text, font, layout.text_w)
        )
        draw.text((layout.text_x, y), fitted, font=font, fill=0)
        y += line_h
