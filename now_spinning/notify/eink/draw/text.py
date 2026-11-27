from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

    from .typeset import Typesetter


def label_size(draw: ImageDraw, text: str, font: FreeTypeFont) -> tuple[float, float]:
    """The width and height of ``text``'s ink with the label's paper around it."""
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    return right - left + 2 * _LABEL_PAD, bottom - top + 2 * _LABEL_PAD


def draw_label(
    draw: ImageDraw, text: str, font: FreeTypeFont, x: float, y: float
) -> None:
    """``text`` in black on paper, so it reads over any shade.

    The paper's top left is at ``(x, y)``, and its size is :func:`label_size`'s."""
    w, h = label_size(draw, text, font)
    # PIL's rectangle includes its far corner.
    draw.rectangle((x, y, x + w - 1, y + h - 1), fill=255)
    left, top, _, _ = draw.textbbox((0, 0), text, font=font)
    draw.text((x + _LABEL_PAD - left, y + _LABEL_PAD - top), text, font=font, fill=0)


_LABEL_PAD = 3
"""Pixels of paper around a label's ink."""


def draw_centered(
    typesetter: Typesetter,
    draw: ImageDraw,
    lines: list[str],
    font: FreeTypeFont,
    cx: int,
    y: int,
) -> None:
    line_h = typesetter.line_height(font)
    for n, line in enumerate(lines):
        draw.text(
            (cx - draw.textlength(line, font=font) / 2, y + n * line_h),
            line,
            font=font,
            fill=0,
        )


def draw_beside(
    typesetter: Typesetter,
    draw: ImageDraw,
    x: float,
    middle: float,
    text: str,
    font: FreeTypeFont,
    band: str = "H",
) -> None:
    """``text`` from ``x``, the ink of ``band`` centred on ``middle``: the
    capitals for a label level with a cell, a figure for a number level with a
    bar."""
    draw.text((x, middle - typesetter.band_center(font, band)), text, font=font, fill=0)


def draw_ink_centered(
    draw: ImageDraw,
    text: str,
    font: FreeTypeFont,
    x: float,
    y: float,
    *,
    fill: int = 0,
) -> None:
    """``text``'s ink centered on ``(x, y)``."""
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text(
        (x - (right - left) / 2 - left, y - (bottom - top) / 2 - top),
        text,
        font=font,
        fill=fill,
    )


def draw_ink_hanging(
    draw: ImageDraw, text: str, font: FreeTypeFont, x: float, top: float
) -> None:
    """``text``'s ink centered across ``x``, its top at ``top``."""
    left, ink_top, right, _ = draw.textbbox((0, 0), text, font=font)
    draw.text((x - (right - left) / 2 - left, top - ink_top), text, font=font, fill=0)


def draw_spaced(
    typesetter: Typesetter,
    draw: ImageDraw,
    font: FreeTypeFont,
    y: float,
    labels: Iterable[tuple[float, str]],
) -> None:
    """Each label from its x, passing over one that would run into the label
    before it."""
    after = float("-inf")
    for x, label in labels:
        if x < after:
            continue
        draw.text((x, y), label, font=font, fill=0)
        after = x + draw.textlength(label, font=font) + typesetter.sp(1)
