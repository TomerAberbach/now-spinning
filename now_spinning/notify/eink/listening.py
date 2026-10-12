"""The listening screen: a year of days as a grid of cells, a column a week,
each shaded by the minutes listened that day."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING, NamedTuple

from .dither import ordered
from .idle import WEEKS
from .screen import ListeningScreen
from .status import draw_centered
from .typeset import MONO, SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_listening(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    listening_screen: ListeningScreen,
    *,
    grayscale: bool,
) -> None:
    label_font = typesetter.font(MONO, LABEL_SIZE)
    texts = _texts(typesetter, draw, listening_screen)
    grid = _grid(typesetter, draw, label_font)

    text_gap = typesetter.sp(2)
    texts_h = sum(typesetter.block_h(lines, font) for lines, font in texts)
    texts_h += text_gap * (len(texts) - 1)
    y = max(0, (typesetter.height - texts_h - typesetter.sp(5) - grid.h) // 2)
    for lines, font in texts:
        draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
        y += typesetter.block_h(lines, font) + text_gap
    y += typesetter.sp(5) - text_gap
    _draw_grid(
        typesetter, image, draw, grid, listening_screen, label_font, y, grayscale
    )


def _texts(
    typesetter: Typesetter, draw: ImageDraw, listening_screen: ListeningScreen
) -> list[tuple[list[str], FreeTypeFont]]:
    """The heading and the subheading, each wrapped to the margins with its
    font."""
    texts = [(listening_screen.heading, typesetter.font(SERIF_DISPLAY, HEADING_SIZE))]
    if listening_screen.subheading is not None:
        texts.append(
            (listening_screen.subheading, typesetter.font(SERIF_TEXT, SUBHEADING_SIZE))
        )
    return [
        (typesetter.wrap(draw, text, font, typesetter.inner_w), font)
        for text, font in texts
    ]


HEADING_SIZE = 0.075
SUBHEADING_SIZE = 0.042
LABEL_SIZE = 0.026


class _Grid(NamedTuple):
    x: int
    pitch: int
    cell: int
    month_h: int
    legend_gap: int

    @property
    def w(self) -> int:
        return self.pitch * _COLUMNS

    @property
    def cells_h(self) -> int:
        return self.pitch * 7

    @property
    def legend_y(self) -> int:
        """Below the cells, measured from their top."""
        return self.cells_h + self.legend_gap

    @property
    def h(self) -> int:
        return self.month_h + self.legend_y + self.cell


def _grid(typesetter: Typesetter, draw: ImageDraw, label_font: FreeTypeFont) -> _Grid:
    """Right-aligned in the margins, beside a column for the weekday labels."""
    label_w = max(draw.textlength(day, font=label_font) for day in _DAY_LABELS)
    pitch = int(typesetter.inner_w - label_w - typesetter.sp(1)) // _COLUMNS
    w = pitch * _COLUMNS
    return _Grid(
        x=typesetter.margin + typesetter.inner_w - w,
        pitch=pitch,
        cell=pitch - max(2, pitch // 5),
        month_h=typesetter.text_h(label_font) + typesetter.sp(1),
        legend_gap=typesetter.sp(2),
    )


def _draw_grid(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    grid: _Grid,
    listening_screen: ListeningScreen,
    label_font: FreeTypeFont,
    y: int,
    grayscale: bool,
) -> None:
    first_day = listening_screen.first_day
    last_day = first_day + timedelta(days=len(listening_screen.minutes) - 1)
    last_monday = _monday(last_day)
    cells_y = y + grid.month_h
    legend_x = _legend_x(typesetter, draw, grid, label_font)

    _draw_month_labels(draw, grid, first_day, last_monday, label_font, y)
    _draw_day_labels(typesetter, draw, grid, label_font, cells_y)
    cells_image = _cells_image(grid, listening_screen, last_monday, legend_x)
    image.paste(ordered(cells_image, grayscale=grayscale), (grid.x, cells_y))
    _draw_legend_labels(typesetter, draw, grid, label_font, legend_x, cells_y)


def _draw_month_labels(
    draw: ImageDraw,
    grid: _Grid,
    first_day: date,
    last_monday: date,
    label_font: FreeTypeFont,
    y: int,
) -> None:
    """A month is named over the week its first Monday begins, and only over
    weeks the history covers."""
    for column in range(_COLUMNS - _LAST_MONTH_LABEL_COLUMNS):
        monday = last_monday - timedelta(weeks=_COLUMNS - 1 - column)
        if monday.day <= 7 and monday >= _monday(first_day):
            x = grid.x + column * grid.pitch
            draw.text((x, y), f"{monday:%b}".upper(), font=label_font, fill=0)


def _draw_day_labels(
    typesetter: Typesetter,
    draw: ImageDraw,
    grid: _Grid,
    label_font: FreeTypeFont,
    cells_y: int,
) -> None:
    for n, day_label in enumerate(_DAY_LABELS):
        row_middle = cells_y + 2 * n * grid.pitch + grid.cell / 2
        _draw_beside(
            typesetter, draw, typesetter.margin, row_middle, day_label, label_font
        )


def _cells_image(
    grid: _Grid, listening_screen: ListeningScreen, last_monday: date, legend_x: int
) -> Image:
    """The day cells and the legend's, drawn in gray on a sheet of their own
    to be dithered into the levels the frame holds, so the type around them
    keeps its antialiasing."""
    from PIL import Image, ImageDraw

    cells_image = Image.new("L", (grid.w, grid.legend_y + grid.cell), 255)
    cells_draw = ImageDraw.Draw(cells_image)
    for offset, minutes in enumerate(listening_screen.minutes):
        day = listening_screen.first_day + timedelta(days=offset)
        column = _COLUMNS - 1 - (last_monday - _monday(day)).days // 7
        x, row_y = column * grid.pitch, day.weekday() * grid.pitch
        _draw_cell(cells_draw, x, row_y, grid.cell, shade(minutes))
    for level in range(len(SHADES)):
        _draw_cell(
            cells_draw, legend_x + level * grid.pitch, grid.legend_y, grid.cell, level
        )
    return cells_image


def _legend_x(
    typesetter: Typesetter, draw: ImageDraw, grid: _Grid, label_font: FreeTypeFont
) -> int:
    """Where the legend's first cell is on the cells' sheet, leaving room for
    the label after the last."""
    more_w = draw.textlength(_MORE, font=label_font)
    return int(grid.w - more_w) - typesetter.sp(1) - len(SHADES) * grid.pitch


def _draw_legend_labels(
    typesetter: Typesetter,
    draw: ImageDraw,
    grid: _Grid,
    label_font: FreeTypeFont,
    legend_x: int,
    cells_y: int,
) -> None:
    legend_middle = cells_y + grid.legend_y + grid.cell / 2
    less_x = (
        grid.x + legend_x - typesetter.sp(1) - draw.textlength(_LESS, font=label_font)
    )
    more_x = grid.x + grid.w - draw.textlength(_MORE, font=label_font)
    _draw_beside(typesetter, draw, less_x, legend_middle, _LESS, label_font)
    _draw_beside(typesetter, draw, more_x, legend_middle, _MORE, label_font)


_COLUMNS = WEEKS + 1
"""The weeks before the current one and the current one. A history shorter than that
leaves the columns before it blank, so a cell is the same size whatever it holds."""

_LAST_MONTH_LABEL_COLUMNS = 2
"""The columns at the right too narrow for a month's name."""

_DAY_LABELS = ("MON", "WED", "FRI", "SUN")
"""Every other row, as the rows run Monday first. The labels are in capitals, as the
other screens' small labels are, so their ink is the cap height alone and centres on
a cell."""

_LESS = "LESS"
_MORE = "MORE"


def shade(minutes: int) -> int:
    """0 for a day with nothing played, and up to ``len(SHADES) - 1`` past the
    longest bound."""
    return sum(1 for bound in SHADE_MINUTES if minutes >= bound)


SHADE_MINUTES = (1, 45, 90, 180)
"""A side runs about 20 minutes, so the bounds are a side or two, a record, and two."""

SHADES = (255, 212, 170, 85, 0)
"""The gray each shade is drawn in before dithering. 212 is between the panel's levels,
so it is made of white and light gray."""


def _draw_beside(
    typesetter: Typesetter,
    draw: ImageDraw,
    x: float,
    middle: float,
    text: str,
    font: FreeTypeFont,
) -> None:
    """``text``'s capitals centred on ``middle``, level with a cell."""
    draw.text((x, middle - typesetter.band_center(font, "H")), text, font=font, fill=0)


def _draw_cell(draw: ImageDraw, x: int, y: int, size: int, level: int) -> None:
    box = (x, y, x + size - 1, y + size - 1)
    if level == 0:
        draw.rectangle(box, outline=SHADES[2], width=1)
        return
    draw.rectangle(box, fill=SHADES[level])


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())
