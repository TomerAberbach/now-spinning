"""The distance screen: the record icon above how much groove the needle has
traced."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..draw.icons import ICON_RECORD, paste_icon
from ..draw.typeset import Typesetter
from ..screen import DistanceScreen
from .heading import Headings
from .scale import ICON_R

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_distance(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    distance_screen: DistanceScreen,
) -> None:
    headings = Headings.of(
        typesetter,
        distance_screen.heading,
        distance_screen.subheading,
        gap=typesetter.sp(2),
    )
    r = round(typesetter.height * ICON_R)
    icon_gap = typesetter.sp(2)
    y = max(0, (typesetter.height - 2 * r - icon_gap - headings.h) // 2)
    paste_icon(image, ICON_RECORD, typesetter.width // 2, y + r, r * 2)
    headings.draw(typesetter, draw, y + 2 * r + icon_gap)
