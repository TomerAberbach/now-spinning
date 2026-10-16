"""The connections screen: the records along a line, oldest music first, and
an arc between two records wherever a name in their credits returns.

After Martin Wattenberg's The Shape of Song (1999-2002), whose arcs join each
passage of a piece to the next place it repeats:
https://turbulence.the-next.org/Works/song
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .dither import nearest
from .screen import Arc, ConnectionsScreen
from .status import draw_headings
from .typeset import MONO, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_connections(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    connections_screen: ConnectionsScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, the arcs rising from the line,
    and each decade named under the record it begins at."""
    label_font = typesetter.font(MONO, LABEL_SIZE)
    top = draw_headings(
        typesetter, draw, connections_screen.heading, connections_screen.subheading
    ) + typesetter.sp(3)
    label_h = typesetter.text_h(label_font)
    baseline = typesetter.height - typesetter.sp(4) - label_h - typesetter.sp(2)
    line = _Line(typesetter.margin, typesetter.inner_w, connections_screen.records)
    image.paste(
        nearest(
            _arcs_image(line, connections_screen, baseline - top), grayscale=grayscale
        ),
        (line.x, top),
    )
    after = float("-inf")
    for at, label in connections_screen.decades:
        x = line.at(at)
        if x < after:
            continue
        draw.text((x, baseline + typesetter.sp(2)), label, font=label_font, fill=0)
        after = x + draw.textlength(label, font=label_font) + typesetter.sp(1)


LABEL_SIZE = 0.026

UNMARKED = 85
"""The panel's dark gray. Its light gray, a pixel wide, dithers into dots."""

ARC_W = 1.5
"""Pixels, for each name two records share, up to three."""

DOT_R = 2
"""Pixels."""

_SUPERSAMPLE = 4


class _Line(NamedTuple):
    x: int
    w: int
    records: int

    def at(self, place: int) -> float:
        """A record's place along the line, in the middle of its share."""
        return self.x + self.w * (place + 0.5) / self.records


def _arcs_image(line: _Line, connections_screen: ConnectionsScreen, h: int) -> Image:
    """The arcs over the line's dots, half ellipses as wide as the records
    they join are apart and flattened alike where the widest would not fit.
    The unmarked go first, so the marked are drawn over them. Drawn larger and
    shrunk, so a curve is smooth."""
    from PIL import Image, ImageDraw

    scale = _SUPERSAMPLE
    sheet = Image.new("L", (line.w * scale, h * scale), 255)
    sheet_draw = ImageDraw.Draw(sheet)
    base = (h - DOT_R - 1) * scale

    def x(place: int) -> float:
        return (line.at(place) - line.x) * scale

    widest = max(x(arc.end) - x(arc.start) for arc in connections_screen.arcs)
    squash = min(1.0, (base - scale) / (widest / 2))
    for arc in sorted(connections_screen.arcs, key=lambda arc: arc.marked):
        _draw_arc(sheet_draw, x(arc.start), x(arc.end), base, squash, arc, scale)
    linked = {
        place for arc in connections_screen.arcs for place in (arc.start, arc.end)
    }
    r = DOT_R * scale
    for place in range(line.records):
        fill = 0 if place in linked else UNMARKED
        sheet_draw.ellipse((x(place) - r, base - r, x(place) + r, base + r), fill=fill)
    return sheet.resize((line.w, h), Image.Resampling.BOX)


def _draw_arc(
    sheet_draw: ImageDraw,
    left: float,
    right: float,
    base: float,
    squash: float,
    arc: Arc,
    scale: int,
) -> None:
    """Thicker for more names shared, and thicker again where marked."""
    half_h = (right - left) / 2 * squash
    width = round((min(arc.shared, 3) * ARC_W + (2 if arc.marked else 0)) * scale)
    sheet_draw.arc(
        (left, base - half_h, right, base + half_h),
        start=180,
        end=360,
        fill=0 if arc.marked else UNMARKED,
        width=width,
    )
