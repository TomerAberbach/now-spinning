"""The trace screen: the last record's tracks as lines stacked down the panel,
each rising with its level and hiding the lines behind it.

After Harold D. Craft Jr.'s plot of successive pulses of the pulsar CP 1919
(Arecibo, 1970), which Peter Saville set on the cover of Joy Division's
*Unknown Pleasures* (1979):
https://www.scientificamerican.com/blog/sa-visual/pop-culture-pulsar-origin-story-of-joy-division-s-unknown-pleasures-album-cover-video/
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ....stats.trace import TraceLine
from ..draw.sheets import LineSheet
from ..draw.typeset import Typesetter
from ..screen import TraceScreen
from .heading import draw_headings

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_trace(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    trace_screen: TraceScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, and the lines below, the first
    track at the top. Each track heard to its end spans the width whatever its
    length, so the lines stack as a block, as the pulsar's do."""
    top = draw_headings(
        typesetter, draw, trace_screen.heading, trace_screen.subheading
    ) + typesetter.sp(2)
    bottom = typesetter.height - typesetter.sp(4)
    _lines(trace_screen, typesetter.inner_w, bottom - top).paste(
        image, (typesetter.margin, top), grayscale=grayscale
    )


RISE = 3.5
"""How high a line rises at the record's loudest, in the spacing between lines,
so a loud passage hides the lines above it."""

LINE_W = 1.5
"""Pixels."""


def _lines(trace_screen: TraceScreen, w: int, h: int) -> LineSheet:
    """Front to back is bottom to top: each line is filled white beneath it
    before it is drawn, so it hides whatever the lines above it reach down
    to."""
    sheet = LineSheet(w, h)
    lines = trace_screen.lines
    spacing = h / (len(lines) - 1 + RISE + 1)
    rise = spacing * RISE
    right = sheet.right
    for at, line in enumerate(lines):
        base = rise + spacing * at
        points = _points(line, base, rise, right)
        sheet.polygon([*points, (right, h), (0.0, h)], fill=255)
        sheet.line(points, fill=0, width=LINE_W)
    return sheet


def _points(
    line: TraceLine | None, base: float, rise: float, right: float
) -> list[tuple[float, float]]:
    """Flat along ``base`` where nothing of the track was heard."""
    if line is None:
        return [(0.0, base), (right, base)]
    start, end = right * line.start, right * line.end
    per_second = (end - start) / max(len(line.levels) - 1, 1)
    points = [
        (start + second * per_second, base - level * rise)
        for second, level in enumerate(line.levels)
    ]
    if line.start > 0:
        points = [(0.0, base), (start, base), *points]
    if line.end < 1:
        points += [(end, base), (right, base)]
    return points
