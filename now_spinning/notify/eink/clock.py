"""The clock screen: a clock face whose hours are shaded by the minutes
listened in them, the morning's on the inner ring and the afternoon's and
evening's on the outer, with its hands at the busiest hour."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from .cells import LESS, MORE, SHADES, Legend, draw_beside
from .dither import ordered
from .screen import ClockScreen
from .status import draw_headings
from .typeset import MONO, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from numpy.typing import NDArray
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw


def draw_clock(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    clock_screen: ClockScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, the face filling what they
    leave, and under it which ring is which and the legend."""
    label_font = typesetter.font(MONO, LABEL_SIZE)
    top = draw_headings(
        typesetter, draw, clock_screen.heading, clock_screen.subheading
    ) + typesetter.sp(2)
    legend = Legend.of(typesetter)
    bottom = typesetter.height - typesetter.sp(4) - legend.cell - typesetter.sp(2)
    face = _Face(typesetter.width // 2, (top + bottom) // 2, (bottom - top) // 2)
    image.paste(
        ordered(_face_image(face.r, clock_screen), grayscale=grayscale),
        (face.cx - face.r, face.cy - face.r),
    )
    _draw_numbers(typesetter, draw, face)
    legend_y = bottom + typesetter.sp(2)
    middle = legend_y + legend.cell / 2
    draw_beside(typesetter, draw, typesetter.margin, middle, _RINGS, label_font)
    more_x = (
        typesetter.margin + typesetter.inner_w - draw.textlength(MORE, font=label_font)
    )
    legend_x = int(more_x) - typesetter.sp(1) - legend.w
    less_x = legend_x - typesetter.sp(1) - draw.textlength(LESS, font=label_font)
    draw_beside(typesetter, draw, less_x, middle, LESS, label_font)
    draw_beside(typesetter, draw, more_x, middle, MORE, label_font)
    image.paste(ordered(legend.image(), grayscale=grayscale), (legend_x, legend_y))


LABEL_SIZE = 0.026

NUMBER_SIZE = 0.13
"""Fractions of the face's radius, from here on."""

NUMBERS = 0.775
"""Where the numbers are centered, between the outer ring and the ticks."""

RIM = 0.967
"""Where the bezel begins."""

TICKS = (0.9, 0.86)
"""Where a minute's tick and an hour's begin, each running out to the bezel."""

OUTER_RING = (0.42, 0.66)
INNER_RING = (0.13, 0.40)

HOUR_HAND = 0.52
MINUTE_HAND = 0.64
"""Short of the numbers, so a hand at half past leaves the 6 whole."""
HOUR_HAND_W = 0.028
MINUTE_HAND_W = 0.018
PIN = 0.045

GAP = 3
"""Pixels of paper between sectors, around a hand and around the pin."""

TICK_W = (1, 3)
"""Pixels wide, a minute's tick and an hour's."""

_RINGS = "INNER AM · OUTER PM"
_HOUR_DEGREES = 30
_MINUTE_DEGREES = 6


class _Face(NamedTuple):
    cx: int
    cy: int
    r: int


def _draw_numbers(typesetter: Typesetter, draw: ImageDraw, face: _Face) -> None:
    number_font = typesetter.font(SERIF_TEXT, face.r * NUMBER_SIZE / typesetter.height)
    for number in range(1, 13):
        radians = math.radians(number * _HOUR_DEGREES)
        x = face.cx + face.r * NUMBERS * math.sin(radians)
        y = face.cy - face.r * NUMBERS * math.cos(radians)
        text = str(number)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=number_font)
        draw.text(
            (x - (right - left) / 2 - left, y - (bottom - top) / 2 - top),
            text,
            font=number_font,
            fill=0,
        )


def _face_image(r: int, clock_screen: ClockScreen) -> Image:
    """The face but its numbers, in gray on a sheet of their own to be
    dithered, so the numbers keep their antialiasing.

    Each pixel is placed by the distance and the angle of its center from the
    face's, which is a pixel's center, so what is the same at every hour is
    the same reflected across either axis and every gap is the same width."""
    from PIL import Image

    rows, columns = np.indices((2 * r + 1, 2 * r + 1)) - r
    radius = np.hypot(columns, rows)
    # Clockwise from twelve, in degrees.
    angle = np.degrees(np.arctan2(columns, -rows)) % 360
    gray = np.full(radius.shape, 255)
    gray = _sectors(gray, r, radius, angle, clock_screen)
    gray = _ticks(gray, r, radius, angle)
    gray[(radius >= r * RIM) & (radius <= r)] = 0
    hour, minute = divmod(clock_screen.hands_at, 60)
    for length, width, degrees in (
        (MINUTE_HAND, MINUTE_HAND_W, minute * _MINUTE_DEGREES),
        (HOUR_HAND, HOUR_HAND_W, ((hour % 12) + minute / 60) * _HOUR_DEGREES),
    ):
        gray = _hand(gray, r, columns, rows, length, width, degrees)
    gray[radius < r * PIN + GAP] = 255
    gray[radius < r * PIN] = 0
    return Image.fromarray(gray.astype(np.uint8), mode="L")


def _sectors(
    gray: NDArray[np.int_],
    r: int,
    radius: NDArray[np.float64],
    angle: NDArray[np.float64],
    clock_screen: ClockScreen,
) -> NDArray[np.int_]:
    """Each hour shaded against the busiest, and an hour with nothing played
    as a one-pixel outline."""

    hour = np.minimum((angle // _HOUR_DEGREES).astype(int), 11)
    within_hour = angle % _HOUR_DEGREES
    nearer_side = np.minimum(within_hour, _HOUR_DEGREES - within_hour)
    from_side = radius * np.sin(np.radians(nearer_side)) - GAP / 2
    pm = radius >= r * (INNER_RING[1] + OUTER_RING[0]) / 2
    low, high = (
        np.where(pm, r * outer, r * inner)
        for inner, outer in zip(INNER_RING, OUTER_RING, strict=True)
    )
    inside = np.minimum(from_side, np.minimum(radius - low, high - radius))
    minutes = np.array(clock_screen.minutes)
    levels = np.ceil((len(SHADES) - 1) * minutes / minutes.max()).astype(int)
    level = levels[np.where(pm, hour + 12, hour)]
    shade = np.array(SHADES)[level]
    shade = np.where(level == 0, np.where(inside >= 1, 255, SHADES[2]), shade)
    return np.where(inside >= 0, shade, gray)


def _ticks(
    gray: NDArray[np.int_],
    r: int,
    radius: NDArray[np.float64],
    angle: NDArray[np.float64],
) -> NDArray[np.int_]:

    minute = np.rint(angle / _MINUTE_DEGREES).astype(int) % 60
    offset = np.abs(angle - minute * _MINUTE_DEGREES)
    offset = np.minimum(offset, 360 - offset)
    across = radius * np.sin(np.radians(offset))
    on_hour = minute % 5 == 0
    start = np.where(on_hour, r * TICKS[1], r * TICKS[0])
    width = np.where(on_hour, TICK_W[1], TICK_W[0])
    tick = (radius >= start) & (radius < r * RIM) & (across < width / 2)
    return np.where(tick, 0, gray)


def _hand(
    gray: NDArray[np.int_],
    r: int,
    columns: NDArray[np.int_],
    rows: NDArray[np.int_],
    length: float,
    width: float,
    degrees: float,
) -> NDArray[np.int_]:
    """A hand from the center out to ``length`` at ``degrees``, black within
    a white edge so it reads over the darkest hour."""

    radians = math.radians(degrees)
    tip_x, tip_y = r * length * math.sin(radians), -r * length * math.cos(radians)
    along = np.clip((columns * tip_x + rows * tip_y) / (tip_x**2 + tip_y**2), 0, 1)
    distance = np.hypot(columns - along * tip_x, rows - along * tip_y)
    half = r * width / 2
    gray = np.where(distance < half + GAP, 255, gray)
    return np.where(distance < half, 0, gray)
