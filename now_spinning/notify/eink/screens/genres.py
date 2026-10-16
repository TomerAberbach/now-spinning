"""The genres screen: the time listened to each genre week by week, as bands
stacked about a middle line and swelling where a genre was listened to more.

After Lee Byron's streamgraph of his own Last.fm listening (2006), whose bands
thicken where an artist was played more:
https://www.benfry.com/fall06/lee/
and the centered baseline of ThemeRiver (Havre, Hetzler and Nowell, 2000), as
Byron and Wattenberg set out in "Stacked Graphs: Geometry & Aesthetics"
(2008).
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import TYPE_CHECKING, NamedTuple

from ..draw.sheets import FillSheet
from ..draw.text import draw_ink_centered
from ..draw.typeset import MONO, SERIF_TEXT, Typesetter
from ..screen import GenresScreen
from .heading import draw_headings

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont


def draw_genres(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    genres_screen: GenresScreen,
    *,
    grayscale: bool,
) -> None:
    """The heading and the subheading above, the bands below them, each
    named at its widest where its name fits, and the months under them."""
    label_font = typesetter.font(MONO, LABEL_SIZE)
    name_font = typesetter.font(SERIF_TEXT, NAME_SIZE)
    top = draw_headings(
        typesetter, draw, genres_screen.heading, genres_screen.subheading
    ) + typesetter.sp(3)
    month_h = typesetter.text_h(label_font) + typesetter.sp(2)
    bottom = typesetter.height - typesetter.sp(4) - month_h
    stream = _Stream.of(genres_screen, typesetter.inner_w, bottom - top)
    stream.sheet().paste(image, (typesetter.margin, top), grayscale=grayscale)
    for band, shade in zip(stream.bands, _shades(len(stream.bands)), strict=True):
        _name(typesetter, draw, name_font, band, shade, typesetter.margin, top)
    _draw_months(typesetter, draw, genres_screen, label_font, bottom + typesetter.sp(2))


LABEL_SIZE = 0.026
NAME_SIZE = 0.036

SHADES = (170, 85, 212)
"""A band's gray, in turn down the stream. White would lose a band against the
paper, and black its name."""

SMOOTHING_WEEKS = 0.6
"""How far a week's minutes spread either side, so the bands swell and narrow
rather than step."""

SEPARATOR_W = 2
"""Pixels of paper between bands."""


class _Band(NamedTuple):
    genre: str
    top: list[float]
    bottom: list[float]
    """Per pixel column, from the stream's top."""


class _Stream(NamedTuple):
    w: int
    h: int
    bands: list[_Band]

    @classmethod
    def of(cls, genres_screen: GenresScreen, w: int, h: int) -> _Stream:
        """Each band's thickness per pixel column, its weekly minutes spread
        by a Gaussian, stacked from a baseline that keeps the stream centered
        on the middle line."""
        weeks = len(genres_screen.bands[0].minutes)
        thick = [
            [_spread(band.minutes, (x + 0.5) / w * weeks - 0.5) for x in range(w)]
            for band in genres_screen.bands
        ]
        totals = [sum(column) for column in zip(*thick, strict=True)]
        scale = h / max(max(totals), 1e-9)
        bands: list[_Band] = []
        under = [h / 2 - total * scale / 2 for total in totals]
        for band, column_thickness in zip(genres_screen.bands, thick, strict=True):
            over = [y + t * scale for y, t in zip(under, column_thickness, strict=True)]
            bands.append(_Band(band.genre, under, over))
            under = over
        return cls(w, h, bands)

    def sheet(self) -> FillSheet:
        """The bands, with a line of paper between them."""
        sheet = FillSheet.blank(self.w, self.h)
        for band, shade in zip(self.bands, _shades(len(self.bands)), strict=True):
            outline = [(x, y) for x, y in enumerate(band.top)]
            outline += [(x, y) for x, y in reversed(list(enumerate(band.bottom)))]
            sheet.polygon(outline, fill=shade)
        for band in self.bands[1:]:
            sheet.line(list(enumerate(band.top)), fill=255, width=SEPARATOR_W)
        return sheet


def _spread(minutes: tuple[int, ...], at: float) -> float:
    return sum(
        week_minutes * math.exp(-((at - week) ** 2) / (2 * SMOOTHING_WEEKS**2))
        for week, week_minutes in enumerate(minutes)
    )


def _shades(count: int) -> list[int]:
    return [SHADES[at % len(SHADES)] for at in range(count)]


def _name(
    typesetter: Typesetter,
    draw: ImageDraw,
    font: FreeTypeFont,
    band: _Band,
    shade: int,
    x0: int,
    y0: int,
) -> None:
    """At the band's widest column where the band stays thick enough for the
    name all along it. White on the dark gray, black otherwise."""
    left, top, right, bottom = draw.textbbox((0, 0), band.genre, font=font)
    thickness = [low - high for high, low in zip(band.top, band.bottom, strict=True)]
    x = _name_column(thickness, round(right - left), bottom - top + typesetter.sp(1))
    if x is None:
        return
    middle = (band.top[x] + band.bottom[x]) / 2
    draw_ink_centered(
        draw, band.genre, font, x0 + x, y0 + middle, fill=255 if shade < 128 else 0
    )


def _name_column(thickness: list[float], w: int, room: float) -> int | None:
    """The thickest column with at least ``room`` all along ``w`` around it."""
    for x in sorted(range(len(thickness)), key=thickness.__getitem__, reverse=True):
        if thickness[x] < room:
            return None
        span = range(x - w // 2, x + w // 2 + 1)
        if span.start < 0 or span.stop > len(thickness):
            continue
        if min(thickness[column] for column in span) >= room:
            return x
    return None


def _draw_months(
    typesetter: Typesetter,
    draw: ImageDraw,
    genres_screen: GenresScreen,
    font: FreeTypeFont,
    y: int,
) -> None:
    """Each month's name under the day it begins, where the stream covers
    it."""
    weeks = len(genres_screen.bands[0].minutes)
    first = genres_screen.first_day
    days = weeks * 7
    day = first.replace(day=1)
    after = float("-inf")
    while day < first + timedelta(days=days):
        if day >= first:
            x = typesetter.margin + typesetter.inner_w * (day - first).days / days
            label = f"{day:%b}".upper()
            if x >= after:
                draw.text((x, y), label, font=font, fill=0)
                after = x + draw.textlength(label, font=font) + typesetter.sp(1)
        day = (day + timedelta(days=32)).replace(day=1)
