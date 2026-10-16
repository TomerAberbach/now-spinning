"""The connections screen: the records along a line, oldest music first, and
an arc between two records wherever a name in their credits returns.

After Martin Wattenberg's The Shape of Song (1999-2002), whose arcs join each
passage of a piece to the next place it repeats:
https://turbulence.the-next.org/Works/song
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..draw.sheets import LineSheet
from ..draw.typeset import MONO, Typesetter
from ..screen import Arc, ConnectionsScreen
from .heading import draw_headings

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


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
    line = _Line(typesetter.margin, typesetter.inner_w, connections_screen.releases)
    _arcs(line, connections_screen, baseline - top).paste(
        image, (line.x, top), grayscale=grayscale
    )
    _draw_decades(
        typesetter,
        draw,
        connections_screen,
        line,
        label_font,
        baseline + typesetter.sp(2),
    )


LABEL_SIZE = 0.026

UNMARKED = 85
"""The panel's dark gray. Its light gray, a pixel wide, dithers into dots."""

ARC_W = 1.5
"""Pixels, for each name two records share, up to three."""

DOT_R = 2
"""Pixels."""


class _Line(NamedTuple):
    x: int
    w: int
    releases: int

    def at(self, place: int) -> float:
        """A record's place along the line, in the middle of its share."""
        return self.x + self.w * (place + 0.5) / self.releases


def _arcs(line: _Line, connections_screen: ConnectionsScreen, h: int) -> LineSheet:
    """The arcs over the line's dots, half ellipses as wide as the records
    they join are apart and flattened alike where the widest would not fit.
    The unmarked go first, so the marked are drawn over them."""
    sheet = LineSheet(line.w, h)
    base = h - DOT_R - 1

    def x(place: int) -> float:
        return line.at(place) - line.x

    widest = max(x(arc.end) - x(arc.start) for arc in connections_screen.arcs)
    squash = min(1.0, (base - 1) / (widest / 2))
    for arc in sorted(connections_screen.arcs, key=lambda arc: arc.marked):
        _draw_arc(sheet, x(arc.start), x(arc.end), base, squash, arc)
    linked = {
        place for arc in connections_screen.arcs for place in (arc.start, arc.end)
    }
    for place in range(line.releases):
        fill = 0 if place in linked else UNMARKED
        sheet.ellipse(
            (x(place) - DOT_R, base - DOT_R, x(place) + DOT_R, base + DOT_R), fill=fill
        )
    return sheet


def _draw_arc(
    sheet: LineSheet, left: float, right: float, base: float, squash: float, arc: Arc
) -> None:
    """Thicker for more names shared, and thicker again where marked."""
    half_h = (right - left) / 2 * squash
    sheet.arc(
        (left, base - half_h, right, base + half_h),
        start=180,
        end=360,
        fill=0 if arc.marked else UNMARKED,
        width=min(arc.shared, 3) * ARC_W + (2 if arc.marked else 0),
    )


def _draw_decades(
    typesetter: Typesetter,
    draw: ImageDraw,
    connections_screen: ConnectionsScreen,
    line: _Line,
    font: FreeTypeFont,
    y: int,
) -> None:
    """Each decade under the record it begins at, where the one before it
    leaves room."""
    after = float("-inf")
    for at, label in connections_screen.decades:
        x = line.at(at)
        if x < after:
            continue
        draw.text((x, y), label, font=font, fill=0)
        after = x + draw.textlength(label, font=font) + typesetter.sp(1)
