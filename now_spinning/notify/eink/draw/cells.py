"""The shaded cells the grid screens are drawn in, and their legend."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, NamedTuple

from .sheets import FillSheet
from .text import draw_beside

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

    from .typeset import Typesetter


def shade_of(count: int, bounds: Sequence[int]) -> int:
    """How many of ``bounds`` ``count`` reaches: 0 for none, and up to
    ``len(SHADES) - 1``."""
    return sum(1 for bound in bounds if count >= bound)


SHADES = (255, 212, 170, 85, 0)
"""The grays the cells are drawn in, lightest first, before dithering. 212 is
between the panel's shades, so it is dithered even where the rest are not."""

LESS = "LESS"
MORE = "MORE"


def cell_of(pitch: int) -> int:
    """A cell's side, leaving a gutter of a fifth of the pitch, two pixels
    at least, to the next."""
    return pitch - max(2, pitch // 5)


def draw_cell(
    onto: Image,
    xy: tuple[int, int],
    size: int,
    shade: int,
    *,
    bilevel: bool,
    grayscale: bool,
) -> None:
    """Shade 0 as an outline, so an empty cell still shows.

    ``bilevel`` dithers a fill in black and white alone, which the panel holds
    evenly over a large cell, where its own grays settle into grain. An outline
    is a shade the frame holds, because a one-pixel line dithered breaks into
    dots."""
    # A sheet a cell, so the dither's pattern starts at the cell's corner and
    # cells of one shade are drawn alike.
    sheet = FillSheet.blank(size, size)
    box = (0, 0, size - 1, size - 1)
    if shade == 0:
        sheet.rectangle(box, outline=SHADES[2] if grayscale else SHADES[-1], width=1)
        sheet.paste(onto, xy, grayscale=grayscale)
    else:
        sheet.rectangle(box, fill=SHADES[shade])
        sheet.paste(onto, xy, grayscale=grayscale and not bilevel)


class Legend(NamedTuple):
    """A cell of each shade, at a fixed size whatever the grid's.

    ``bilevel`` is the grid's, so the legend's shades match its cells'."""

    pitch: int
    cell: int
    bilevel: bool

    @classmethod
    def of(cls, typesetter: Typesetter, *, bilevel: bool) -> Legend:
        pitch = round(typesetter.height * LEGEND_PITCH)
        return cls(pitch, cell_of(pitch), bilevel)

    @property
    def w(self) -> int:
        return len(SHADES) * self.pitch

    def draw_ending_at(
        self,
        typesetter: Typesetter,
        image: Image,
        draw: ImageDraw,
        font: FreeTypeFont,
        right: float,
        y: int,
        *,
        grayscale: bool,
    ) -> None:
        """ "LESS", a cell of each shade, and "MORE" ending at ``right``, the
        cells' top at ``y``."""
        middle = y + self.cell / 2
        more_x = right - draw.textlength(MORE, font=font)
        cells_x = int(more_x) - typesetter.sp(1) - self.w
        less_x = cells_x - typesetter.sp(1) - draw.textlength(LESS, font=font)
        draw_beside(typesetter, draw, less_x, middle, LESS, font)
        draw_beside(typesetter, draw, more_x, middle, MORE, font)
        for shade in range(len(SHADES)):
            xy = (cells_x + shade * self.pitch, y)
            draw_cell(
                image, xy, self.cell, shade, bilevel=self.bilevel, grayscale=grayscale
            )


LEGEND_PITCH = 0.026
"""A fraction of the panel's height."""
