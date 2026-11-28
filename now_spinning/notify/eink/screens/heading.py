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
    """Centered from the top, each elided past its last line. Answers where
    they end."""
    texts = [(heading, SERIF_DISPLAY, HEADING_SIZE, HEADING_MAX_LINES)]
    if subheading is not None:
        texts.append((subheading, SERIF_TEXT, TEXT_SIZE, SUBHEADING_MAX_LINES))
    y = typesetter.sp(4)
    for text, name, size, max_lines in texts:
        lines, font, _ = typesetter.fit_line(
            draw, text, name, (size,), typesetter.inner_w, max_lines=max_lines
        )
        draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
        y += typesetter.block_h(lines, font) + typesetter.sp(1)
    return y


HEADING_MAX_LINES = 6
SUBHEADING_MAX_LINES = 3
"""With the heading's, leaves three tenths of the panel's height below them."""
