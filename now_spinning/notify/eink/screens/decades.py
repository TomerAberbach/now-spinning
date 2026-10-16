"""The decades screen: how long the music of each decade was listened to, as
a bar a decade."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from ..draw.sheets import FillSheet
from ..draw.text import draw_ink_hanging
from ..draw.typeset import SERIF_TEXT, Typesetter
from ..panel import DARK_GRAY
from ..screen import DecadesScreen
from .heading import draw_headings
from .scale import CAPTION_SIZE

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_decades(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    decades_screen: DecadesScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, and the bars filling what they
    leave, each with its amount above it and its decade below."""
    label_font = typesetter.font(SERIF_TEXT, CAPTION_SIZE)
    y = draw_headings(
        typesetter, draw, decades_screen.heading, decades_screen.subheading
    )
    label_h = typesetter.line_height(label_font)
    top = y + typesetter.sp(4) + label_h + typesetter.sp(1)
    baseline = typesetter.height - typesetter.sp(4) - label_h - typesetter.sp(1)
    chart = _Chart(typesetter.margin, top, typesetter.inner_w, baseline - top)
    bars = _bars(chart, decades_screen)
    pitch = chart.w / len(bars)
    bar_w = round(min(pitch * BAR_SHARE, typesetter.height * MAX_BAR_W))
    _bar_sheet(chart, bars, bar_w).paste(image, (chart.x, chart.y), grayscale=grayscale)
    gap = typesetter.sp(1)
    for bar, (middle, bar_top) in zip(decades_screen.bars, bars, strict=True):
        draw_ink_hanging(draw, bar.amount, label_font, middle, bar_top - gap - label_h)
        draw_ink_hanging(draw, bar.decade, label_font, middle, baseline + gap)


BAR_SHARE = 0.6
"""Of the room each decade has."""

MAX_BAR_W = 0.09
"""A fraction of the panel's height, so a few decades are not drawn as slabs."""

_MIN_BAR_H = 2
"""So a decade listened to at all shows a bar."""


class _Chart(NamedTuple):
    x: int
    y: int
    w: int
    h: int


class _Bar(NamedTuple):
    middle: int
    top: int
    """On the panel, where the bar begins, or the baseline for no bar."""


def _bars(chart: _Chart, decades_screen: DecadesScreen) -> list[_Bar]:
    """Each decade's bar, centered in an equal share of the width, its height
    by its minutes against the most."""
    pitch = chart.w / len(decades_screen.bars)
    most = max(bar.minutes for bar in decades_screen.bars)
    bars: list[_Bar] = []
    for at, bar in enumerate(decades_screen.bars):
        h = round(chart.h * bar.minutes / most)
        if bar.minutes:
            h = max(h, _MIN_BAR_H)
        middle = round(chart.x + pitch * (at + 0.5))
        bars.append(_Bar(middle, chart.y + chart.h - h))
    return bars


def _bar_sheet(chart: _Chart, bars: list[_Bar], bar_w: int) -> FillSheet:
    sheet = FillSheet.blank(chart.w, chart.h)
    half = bar_w // 2
    for bar in bars:
        x, top = bar.middle - chart.x, bar.top - chart.y
        if top < chart.h:
            sheet.rectangle((x - half, top, x + half, chart.h - 1), fill=DARK_GRAY)
    return sheet
