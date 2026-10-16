"""The shaded cells the grid screens are drawn in, and their legend."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

    from .typeset import Typesetter


def level_of(count: int, bounds: Sequence[int]) -> int:
    """How many of ``bounds`` ``count`` reaches: 0 for none, and up to
    ``len(SHADES) - 1``."""
    return sum(1 for bound in bounds if count >= bound)


SHADES = (255, 212, 170, 85, 0)
"""The gray each level is drawn in before dithering. 212 is between the panel's levels,
so it is made of white and light gray."""

LESS = "LESS"
MORE = "MORE"


def draw_cell(draw: ImageDraw, x: int, y: int, size: int, level: int) -> None:
    """Level 0 as an outline, so an empty cell still shows."""
    box = (x, y, x + size - 1, y + size - 1)
    if level == 0:
        draw.rectangle(box, outline=SHADES[2], width=1)
        return
    draw.rectangle(box, fill=SHADES[level])


def draw_beside(
    typesetter: Typesetter,
    draw: ImageDraw,
    x: float,
    middle: float,
    text: str,
    font: FreeTypeFont,
) -> None:
    """``text``'s capitals centred on ``middle``, level with a cell."""
    draw.text((x, middle - typesetter.band_center(font, "H")), text, font=font, fill=0)
