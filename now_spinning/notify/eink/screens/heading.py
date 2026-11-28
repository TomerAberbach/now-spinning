"""The heading and the subheading an idle screen opens with."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..draw.text import draw_centered
from ..draw.typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter
from .scale import HEADING_SIZE, TEXT_SIZE

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_headings(
    typesetter: Typesetter,
    draw: ImageDraw,
    heading: str,
    subheading: str | None,
) -> int:
    """Centered from the top. Answers where they end."""
    gap = typesetter.sp(1)
    headings = Headings.of(typesetter, heading, subheading, gap=gap)
    y = typesetter.sp(4)
    headings.draw(typesetter, draw, y)
    return y + headings.h + gap


class Headings(NamedTuple):
    """A heading and its subheading set to the margins, each elided past its
    last line."""

    blocks: list[_Block]
    gap: int

    @classmethod
    def of(
        cls, typesetter: Typesetter, heading: str, subheading: str | None, *, gap: int
    ) -> Headings:
        """``gap`` is between the two."""
        texts = [(heading, SERIF_DISPLAY, HEADING_SIZE, HEADING_MAX_LINES)]
        if subheading is not None:
            texts.append((subheading, SERIF_TEXT, TEXT_SIZE, SUBHEADING_MAX_LINES))
        blocks: list[_Block] = []
        for text, name, size, max_lines in texts:
            lines, font, _ = typesetter.fit_line(
                text, name, (size,), typesetter.inner_w, max_lines=max_lines
            )
            blocks.append(_Block(lines, font, typesetter.block_h(lines, font)))
        return cls(blocks, gap)

    @property
    def h(self) -> int:
        return sum(block.h for block in self.blocks) + self.gap * (len(self.blocks) - 1)

    def draw(self, typesetter: Typesetter, draw: ImageDraw, y: int) -> None:
        """Centered across the panel, from ``y`` down."""
        for lines, font, h in self.blocks:
            draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
            y += h + self.gap


class _Block(NamedTuple):
    lines: list[str]
    font: FreeTypeFont
    h: int


HEADING_MAX_LINES = 6
SUBHEADING_MAX_LINES = 4
"""With the heading's, leaves a quarter of the panel's height below them."""
