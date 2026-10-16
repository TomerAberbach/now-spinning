"""The collection screen: every record in the collection as a cell, shaded by
how often it was played, the most played first."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple

from .cells import LESS, MORE, SHADES, draw_beside, draw_cell, level_of
from .dither import ordered
from .screen import CollectionScreen
from .status import draw_headings
from .typeset import MONO, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_collection(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    collection_screen: CollectionScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, the cells filling what they
    leave, and the legend under the cells."""
    label_font = typesetter.font(MONO, LABEL_SIZE)
    top = draw_headings(
        typesetter, draw, collection_screen.heading, collection_screen.subheading
    ) + typesetter.sp(3)
    legend = _Legend.of(typesetter)
    bottom = typesetter.height - typesetter.sp(4) - legend.cell - typesetter.sp(3)
    grid = _grid(typesetter, len(collection_screen.plays), bottom - top)
    y = top + (bottom - top - grid.h) // 2
    image.paste(
        ordered(_cells_image(grid, collection_screen), grayscale=grayscale),
        (grid.x, y),
    )
    legend_y = y + grid.h + typesetter.sp(3)
    middle = legend_y + legend.cell / 2
    more_x = grid.x + grid.w - draw.textlength(MORE, font=label_font)
    legend_x = int(more_x) - typesetter.sp(1) - legend.w
    less_x = legend_x - typesetter.sp(1) - draw.textlength(LESS, font=label_font)
    draw_beside(typesetter, draw, less_x, middle, LESS, label_font)
    draw_beside(typesetter, draw, more_x, middle, MORE, label_font)
    image.paste(ordered(legend.image(), grayscale=grayscale), (legend_x, legend_y))


LABEL_SIZE = 0.026

PLAY_BOUNDS = (1, 2, 3, 5)
"""The plays each darker shade begins at: once, twice, three or four times, and
more."""

LEGEND_PITCH = 0.026
"""A fraction of the panel's height."""

MAX_PITCH = 0.12
"""A fraction of the panel's height, so a small collection is not drawn as tiles."""


class _Grid(NamedTuple):
    x: int
    columns: int
    rows: int
    pitch: int
    cell: int

    @property
    def w(self) -> int:
        return self.columns * self.pitch

    @property
    def h(self) -> int:
        return self.rows * self.pitch


def _grid(typesetter: Typesetter, count: int, room_h: int) -> _Grid:
    """The columns that give the largest cells in the room, centered."""
    room_w = typesetter.inner_w
    cap = typesetter.height * MAX_PITCH
    pitch, columns = max(
        (
            int(min(room_w / columns, room_h / math.ceil(count / columns), cap)),
            -columns,
        )
        for columns in range(1, count + 1)
    )
    columns = -columns
    rows = math.ceil(count / columns)
    return _Grid(
        x=typesetter.margin + (room_w - columns * pitch) // 2,
        columns=columns,
        rows=rows,
        pitch=pitch,
        cell=pitch - max(2, pitch // 5),
    )


def _cells_image(grid: _Grid, collection_screen: CollectionScreen) -> Image:
    """The cells in gray on a sheet of their own to be dithered, so the type
    around them keeps its antialiasing."""
    from PIL import Image, ImageDraw

    cells_image = Image.new("L", (grid.w, grid.h), 255)
    cells_draw = ImageDraw.Draw(cells_image)
    for at, plays in enumerate(collection_screen.plays):
        row, column = divmod(at, grid.columns)
        draw_cell(
            cells_draw,
            column * grid.pitch,
            row * grid.pitch,
            grid.cell,
            level_of(plays, PLAY_BOUNDS),
        )
    return cells_image


class _Legend(NamedTuple):
    """A cell of each shade, at a fixed size whatever the grid's."""

    pitch: int
    cell: int

    @classmethod
    def of(cls, typesetter: Typesetter) -> _Legend:
        pitch = round(typesetter.height * LEGEND_PITCH)
        return cls(pitch, pitch - max(2, pitch // 5))

    @property
    def w(self) -> int:
        return len(SHADES) * self.pitch

    def image(self) -> Image:
        from PIL import Image, ImageDraw

        legend_image = Image.new("L", (self.w, self.cell), 255)
        legend_draw = ImageDraw.Draw(legend_image)
        for level in range(len(SHADES)):
            draw_cell(legend_draw, level * self.pitch, 0, self.cell, level)
        return legend_image
