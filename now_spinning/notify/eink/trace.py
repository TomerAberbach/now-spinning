"""The trace screen: the last record's tracks as lines stacked down the panel,
each rising with its level and hiding the lines behind it.

After Harold D. Craft Jr.'s plot of successive pulses of the pulsar CP 1919
(Arecibo, 1970), which Peter Saville set on the cover of Joy Division's
*Unknown Pleasures* (1979):
https://www.scientificamerican.com/blog/sa-visual/pop-culture-pulsar-origin-story-of-joy-division-s-unknown-pleasures-album-cover-video/
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .dither import nearest
from .screen import TraceScreen
from .status import draw_headings
from .typeset import Typesetter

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
    track at the top. Each track spans the width whatever its length, so the
    lines stack as a block, as the pulsar's do."""
    top = draw_headings(
        typesetter, draw, trace_screen.heading, trace_screen.subheading
    ) + typesetter.sp(2)
    bottom = typesetter.height - typesetter.sp(4)
    image.paste(
        nearest(
            _lines_image(trace_screen, typesetter.inner_w, bottom - top),
            grayscale=grayscale,
        ),
        (typesetter.margin, top),
    )


RISE = 3.5
"""How high a line rises at the record's loudest, in the spacing between lines,
so a loud passage hides the lines above it."""

LINE_W = 1.5
"""Pixels."""

_SUPERSAMPLE = 4
"""Drawn this many times larger and shrunk, so a line's slopes are smooth."""


def _lines_image(trace_screen: TraceScreen, w: int, h: int) -> Image:
    """Front to back is bottom to top: each line is filled white beneath it
    before it is drawn, so it hides whatever the lines above it reach down
    to."""
    from PIL import Image, ImageDraw

    scale = _SUPERSAMPLE
    lines = trace_screen.lines
    spacing = h * scale / (len(lines) - 1 + RISE + 1)
    rise = spacing * RISE
    sheet = Image.new("L", (w * scale, h * scale), 255)
    sheet_draw = ImageDraw.Draw(sheet)
    for at, line in enumerate(lines):
        base = rise + spacing * at
        per_second = (w * scale - 1.0) / max(len(line) - 1, 1)
        points = [
            (second * per_second, base - level * rise)
            for second, level in enumerate(line)
        ]
        sheet_draw.polygon(
            [*points, (w * scale - 1.0, h * scale), (0.0, h * scale)], fill=255
        )
        sheet_draw.line(points, fill=0, width=round(LINE_W * scale), joint="curve")
    return sheet.resize((w, h), Image.Resampling.BOX)
