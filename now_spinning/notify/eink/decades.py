"""The decades screen: how long the music of each decade was listened to, as
a bar a decade."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from .dither import ordered
from .screen import DecadesScreen
from .status import HEADING_SIZE, TEXT_SIZE, draw_centered
from .typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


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
    label_font = typesetter.font(SERIF_TEXT, LABEL_SIZE)
    y = _draw_texts(typesetter, draw, decades_screen)
    label_h = typesetter.line_height(label_font)
    top = y + typesetter.sp(4) + label_h + typesetter.sp(1)
    baseline = typesetter.height - typesetter.sp(4) - label_h - typesetter.sp(1)
    chart = _Chart(typesetter.margin, top, typesetter.inner_w, baseline - top)
    bars = _bars(chart, decades_screen)
    pitch = chart.w / len(bars)
    bar_w = round(min(pitch * BAR_SHARE, typesetter.height * MAX_BAR_W))
    image.paste(
        ordered(_bars_image(chart, bars, bar_w), grayscale=grayscale),
        (chart.x, chart.y),
    )
    gap = typesetter.sp(1)
    for bar, (middle, bar_top) in zip(decades_screen.bars, bars, strict=True):
        _draw_label(draw, bar.amount, label_font, middle, bar_top - gap - label_h)
        _draw_label(draw, bar.decade, label_font, middle, baseline + gap)


def _draw_texts(
    typesetter: Typesetter, draw: ImageDraw, decades_screen: DecadesScreen
) -> int:
    """The heading and the subheading, centered from the top. Answers where
    they end."""
    heading_font = typesetter.font(SERIF_DISPLAY, HEADING_SIZE)
    texts = [(decades_screen.heading, heading_font)]
    if decades_screen.subheading is not None:
        texts.append(
            (decades_screen.subheading, typesetter.font(SERIF_TEXT, TEXT_SIZE))
        )
    y = typesetter.sp(4)
    for text, font in texts:
        lines = typesetter.wrap(draw, text, font, typesetter.inner_w)
        draw_centered(typesetter, draw, lines, font, typesetter.width // 2, y)
        y += typesetter.block_h(lines, font) + typesetter.sp(1)
    return y


LABEL_SIZE = 0.036

BAR = 85
"""The panel's dark gray."""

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


def _bars_image(chart: _Chart, bars: list[_Bar], bar_w: int) -> Image:
    """The bars in gray on a sheet of their own to be dithered, so the type
    around them keeps its antialiasing."""
    from PIL import Image, ImageDraw

    bars_image = Image.new("L", (chart.w, chart.h), 255)
    bars_draw = ImageDraw.Draw(bars_image)
    half = bar_w // 2
    for bar in bars:
        x, top = bar.middle - chart.x, bar.top - chart.y
        if top < chart.h:
            bars_draw.rectangle((x - half, top, x + half, chart.h - 1), fill=BAR)
    return bars_image


def _draw_label(
    draw: ImageDraw, text: str, font: FreeTypeFont, middle: int, y: int
) -> None:
    """Centered on ``middle``, its ink's top at ``y``."""
    left, top, right, _ = draw.textbbox((0, 0), text, font=font)
    draw.text((middle - (right - left) / 2 - left, y - top), text, font=font, fill=0)
