"""The distance screen: the record icon above how much groove the needle has
traced."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..draw.icons import ICON_RECORD, paste_icon
from ..draw.text import draw_centered
from ..draw.typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter
from ..screen import DistanceScreen
from .scale import HEADING_SIZE, ICON_R, TEXT_SIZE

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_distance(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    distance_screen: DistanceScreen,
) -> None:
    texts = _texts(typesetter, draw, distance_screen)
    r = round(typesetter.height * ICON_R)
    text_gap = typesetter.sp(2)
    texts_h = sum(typesetter.block_h(lines, font) for lines, font in texts)
    texts_h += text_gap * (len(texts) - 1)
    icon_gap = typesetter.sp(2)
    y = max(0, (typesetter.height - 2 * r - icon_gap - texts_h) // 2)
    cx = typesetter.width // 2
    paste_icon(image, ICON_RECORD, cx, y + r, r * 2)
    y += 2 * r + icon_gap
    for lines, font in texts:
        draw_centered(typesetter, draw, lines, font, cx, y)
        y += typesetter.block_h(lines, font) + text_gap


def _texts(
    typesetter: Typesetter, draw: ImageDraw, distance_screen: DistanceScreen
) -> list[tuple[list[str], FreeTypeFont]]:
    """The heading and the subheading, each wrapped to the margins with its
    font."""
    texts = [(distance_screen.heading, typesetter.font(SERIF_DISPLAY, HEADING_SIZE))]
    if distance_screen.subheading is not None:
        texts.append(
            (distance_screen.subheading, typesetter.font(SERIF_TEXT, TEXT_SIZE))
        )
    return [
        (typesetter.wrap(draw, text, font, typesetter.inner_w), font)
        for text, font in texts
    ]
