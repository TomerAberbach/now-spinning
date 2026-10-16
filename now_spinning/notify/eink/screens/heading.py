"""The heading and the subheading an idle screen opens with."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..draw.text import draw_centered
from ..draw.typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter
from .scale import HEADING_SIZE, TEXT_SIZE

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw


def draw_headings(
    typesetter: Typesetter,
    draw: ImageDraw,
    heading: str,
    subheading: str | None,
) -> int:
    """Centered from the top. Answers where they end."""
    texts = [(heading, typesetter.font(SERIF_DISPLAY, HEADING_SIZE))]
    if subheading is not None:
        texts.append((subheading, typesetter.font(SERIF_TEXT, TEXT_SIZE)))
    y = typesetter.sp(4)
    for text, font in texts:
        lines = typesetter.wrap(draw, text, font, typesetter.inner_w)
        draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
        y += typesetter.block_h(lines, font) + typesetter.sp(1)
    return y
