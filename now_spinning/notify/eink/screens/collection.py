"""The collection screen: every record in the collection as a cell, shaded by
how often it was played, the most played first."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple

from ..draw.cells import Legend, cell_of, draw_cell, shade_of
from ..draw.typeset import MONO, Typesetter
from ..screen import CollectionScreen
from .heading import draw_headings
from .scale import LABEL_SIZE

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
    legend = Legend.of(typesetter, bilevel=BILEVEL)
    bottom = typesetter.height - typesetter.sp(4) - legend.cell - typesetter.sp(3)
    grid = _grid(typesetter, len(collection_screen.plays), bottom - top)
    y = top + (bottom - top - grid.h) // 2
    _draw_cells(image, grid, collection_screen, y, grayscale=grayscale)
    legend.draw_ending_at(
        typesetter,
        image,
        draw,
        label_font,
        grid.x + grid.w,
        y + grid.h + typesetter.sp(3),
        grayscale=grayscale,
    )


PLAY_BOUNDS = (1, 2, 3, 5)
"""The plays each darker shade begins at: once, twice, three or four times, and
more."""

BILEVEL = True
"""The grid's and the legend's. A small collection's cells are large enough for the
panel's grays to settle into grain, and a large one's are drawn as they are so the
screen keeps its texture as the collection grows."""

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
        cell=cell_of(pitch),
    )


def _draw_cells(
    image: Image,
    grid: _Grid,
    collection_screen: CollectionScreen,
    y: int,
    *,
    grayscale: bool,
) -> None:
    for at, plays in enumerate(collection_screen.plays):
        row, column = divmod(at, grid.columns)
        draw_cell(
            image,
            (grid.x + column * grid.pitch, y + row * grid.pitch),
            grid.cell,
            shade_of(plays, PLAY_BOUNDS),
            bilevel=BILEVEL,
            grayscale=grayscale,
        )
