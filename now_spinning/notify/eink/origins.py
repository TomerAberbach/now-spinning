"""The origins screen: where a record was made, as points on a map of the land
around them labelled with their stages, home marked among them, and the
companies named under the map."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, NamedTuple

from .dither import ordered
from .land import land
from .screen import OriginsScreen, origin_text, stage_label
from .status import TEXT_SIZE, draw_centered
from .typeset import SERIF_DISPLAY, SERIF_TEXT, Typesetter

if TYPE_CHECKING:
    from collections.abc import Iterable

    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw
    from PIL.ImageFont import FreeTypeFont

    from ...collection.places import Place


def draw_origins(
    typesetter: Typesetter,
    image: Image,
    draw: ImageDraw,
    origins_screen: OriginsScreen,
    *,
    grayscale: bool,
) -> None:
    """The record above, the map below it filling what the text leaves, and
    the companies under the map. Where the text leaves too little, the map is
    left out."""
    title_font = typesetter.font(SERIF_DISPLAY, HEADING_SIZE)
    artist_font = typesetter.font(SERIF_TEXT, TEXT_SIZE)
    caption_font = typesetter.font(SERIF_TEXT, CAPTION_SIZE)
    label_font = typesetter.font(SERIF_TEXT, LABEL_SIZE)
    room = typesetter.inner_w
    title = typesetter.wrap(draw, origins_screen.title, title_font, room)
    artist = typesetter.wrap(draw, origins_screen.artist, artist_font, room)
    caption = _caption_lines(
        typesetter,
        draw,
        [origin_text(origin) for origin in origins_screen.origins],
        caption_font,
        room,
    )
    cx = typesetter.width // 2
    y = typesetter.sp(4)
    draw_centered(typesetter, draw, title, title_font, cx, y)
    y += typesetter.block_h(title, title_font) + typesetter.sp(1)
    draw_centered(typesetter, draw, artist, artist_font, cx, y)
    y += typesetter.block_h(artist, artist_font) + typesetter.sp(3)
    caption_h = typesetter.block_h(caption, caption_font)
    bottom = typesetter.height - typesetter.sp(4) - caption_h - typesetter.sp(3)
    frame = _Frame(typesetter.margin, y, room, bottom - y)
    if frame.h >= typesetter.height * MIN_MAP_HEIGHT:
        _draw_map(image, draw, frame, origins_screen, label_font, typesetter, grayscale)
    draw_centered(
        typesetter, draw, caption, caption_font, cx, bottom + typesetter.sp(3)
    )


def _caption_lines(
    typesetter: Typesetter,
    draw: ImageDraw,
    phrases: list[str],
    font: FreeTypeFont,
    room: int,
) -> list[str]:
    """The phrases joined by a dot, broken only between two of them, so a
    company's name stays on one line. A phrase too long for a line alone is
    wrapped within itself."""
    lines: list[str] = []
    for phrase in phrases:
        joined = f"{lines[-1]}{_SEPARATOR}{phrase}" if lines else phrase
        if lines and draw.textlength(joined, font=font) <= room:
            lines[-1] = joined
        elif draw.textlength(phrase, font=font) <= room:
            lines.append(phrase)
        else:
            lines.extend(typesetter.wrap(draw, phrase, font, room))
    return lines


_SEPARATOR = " · "

HEADING_SIZE = 0.075
CAPTION_SIZE = 0.036
LABEL_SIZE = 0.036
DOT_R = 0.012
"""A fraction of the panel's height."""

MIN_MAP_HEIGHT = 0.15
"""A fraction of the panel's height."""

HOUSE_SCALE = 1.15
"""Half the house's width, in dots' radii. At 1 the house covers a dot's
area but reads as smaller, because its roof narrows to a point."""

LAND = 170
"""The panel's light gray."""

HOME_LABEL = "Home"


def _draw_map(
    image: Image,
    draw: ImageDraw,
    frame: _Frame,
    origins_screen: OriginsScreen,
    label_font: FreeTypeFont,
    typesetter: Typesetter,
    grayscale: bool,
) -> None:
    """The land first, then the points, then each point's label where it
    fits clear of the points and the labels already placed."""
    places = [origin.place for origin in origins_screen.origins]
    home = origins_screen.home
    projection = _Projection.around(
        [*places, *([] if home is None else [home])], frame.w, frame.h
    )
    image.paste(
        ordered(_land_image(projection, frame), grayscale=grayscale), (frame.x, frame.y)
    )
    dot = max(3, round(typesetter.height * DOT_R))
    marks = [
        (frame.at(projection.xy(origin.place)), stage_label(origin), False)
        for origin in origins_screen.origins
    ]
    if home is not None:
        marks.append((frame.at(projection.xy(home)), HOME_LABEL, True))
    house = round(dot * HOUSE_SCALE)
    taken = [_box_around(xy, house if is_home else dot) for xy, _, is_home in marks]
    # Home first, so a stage done near home shows on the house.
    for xy, _, is_home in sorted(marks, key=lambda mark: not mark[2]):
        if is_home:
            _draw_house(draw, xy, house)
        else:
            _draw_dot(draw, xy, dot)
    gap = typesetter.sp(1)
    for xy, label, is_home in marks:
        clearance = (house if is_home else dot) + gap
        box = _label_box(draw, label, label_font, xy, clearance, frame, taken)
        if box is not None:
            _draw_label(draw, label, label_font, box)
            taken.append(box)


_Box = tuple[float, float, float, float]


def _label_box(
    draw: ImageDraw,
    label: str,
    font: FreeTypeFont,
    xy: tuple[float, float],
    clearance: float,
    frame: _Frame,
    taken: list[_Box],
) -> _Box | None:
    """Right of the point, then left, above and below, wherever the label
    stays in the frame and overlaps nothing. None where no side has room."""
    x, y = xy
    left, top, right, bottom = draw.textbbox((0, 0), label, font=font)
    w, h = right - left + 2 * _LABEL_PAD, bottom - top + 2 * _LABEL_PAD
    for bx, by in (
        (x + clearance, y - h / 2),
        (x - clearance - w, y - h / 2),
        (x - w / 2, y - clearance - h),
        (x - w / 2, y + clearance),
    ):
        box = (bx, by, bx + w, by + h)
        inside = (
            bx >= frame.x
            and by >= frame.y
            and box[2] <= frame.x + frame.w
            and box[3] <= frame.y + frame.h
        )
        if inside and not any(_overlap(box, other) for other in taken):
            return box
    return None


_LABEL_PAD = 3


def _draw_label(draw: ImageDraw, label: str, font: FreeTypeFont, box: _Box) -> None:
    """On white, so the label reads over the land."""
    draw.rectangle(box, fill=255)
    left, top, _, _ = draw.textbbox((0, 0), label, font=font)
    draw.text(
        (box[0] + _LABEL_PAD - left, box[1] + _LABEL_PAD - top),
        label,
        font=font,
        fill=0,
    )


def _overlap(one: _Box, other: _Box) -> bool:
    return not (
        one[2] <= other[0]
        or other[2] <= one[0]
        or one[3] <= other[1]
        or other[3] <= one[1]
    )


def _box_around(xy: tuple[float, float], r: float) -> _Box:
    x, y = xy
    return (x - r, y - r, x + r, y + r)


class _Frame(NamedTuple):
    x: int
    y: int
    w: int
    h: int

    def at(self, xy: tuple[float, float]) -> tuple[float, float]:
        return (self.x + xy[0], self.y + xy[1])


class _Projection(NamedTuple):
    """Equirectangular, with longitude shrunk by the cosine of the middle
    latitude so the land keeps its shape at that latitude. Longitudes are
    taken within half a turn of ``meridian``, so points either side of the
    antimeridian sit side by side."""

    meridian: float
    west: float
    north: float
    squeeze: float
    """The cosine of the middle latitude."""
    px_per_degree: float

    @classmethod
    def around(cls, places: list[Place], w: int, h: int) -> _Projection:
        """Fits ``places`` with a margin around them, spanning at least
        ``MIN_SPAN`` degrees so points close together show the land they are
        in, and widened to the frame's shape."""
        meridian = _middle_longitude([place.longitude for place in places])
        south = min(place.latitude for place in places)
        north = max(place.latitude for place in places)
        middle = (south + north) / 2
        squeeze = math.cos(math.radians(middle))
        longitudes = [_near(place.longitude, meridian) for place in places]
        west = min(longitudes) * squeeze
        east = max(longitudes) * squeeze
        span_x = max(east - west, MIN_SPAN) * (1 + 2 * MARGIN)
        span_y = max(north - south, MIN_SPAN * h / w) * (1 + 2 * MARGIN)
        px_per_degree = min(w / span_x, h / span_y)
        center_x, center_y = (west + east) / 2, (south + north) / 2
        return cls(
            meridian=meridian,
            west=center_x - w / px_per_degree / 2,
            north=center_y + h / px_per_degree / 2,
            squeeze=squeeze,
            px_per_degree=px_per_degree,
        )

    def xy(self, place: Place) -> tuple[float, float]:
        return self.lonlat((_near(place.longitude, self.meridian), place.latitude))

    def line(
        self, points: tuple[tuple[float, float], ...]
    ) -> list[tuple[float, float]]:
        """Moved whole by the turn that brings its middle nearest the
        meridian, so an outline stays in one piece."""
        longitudes = [longitude for longitude, _ in points]
        middle = (min(longitudes) + max(longitudes)) / 2
        turn = _near(middle, self.meridian) - middle
        return [
            self.lonlat((longitude + turn, latitude)) for longitude, latitude in points
        ]

    def lonlat(self, point: tuple[float, float]) -> tuple[float, float]:
        longitude, latitude = point
        return (
            (longitude * self.squeeze - self.west) * self.px_per_degree,
            (self.north - latitude) * self.px_per_degree,
        )


def _middle_longitude(longitudes: list[float]) -> float:
    """The middle of the narrowest arc holding every longitude, across the
    antimeridian where that arc is narrower."""
    ordered = sorted(longitudes)
    count = len(ordered)
    # The widest gap between neighbours, around the circle, is the part of the
    # world the arc leaves out.
    after = max(
        range(count),
        key=lambda at: (ordered[(at + 1) % count] - ordered[at]) % 360,
    )
    west, east = ordered[(after + 1) % count], ordered[after]
    return west + (east - west) % 360 / 2


def _near(longitude: float, meridian: float) -> float:
    """``longitude`` within half a turn of ``meridian``."""
    return meridian + (longitude - meridian + 180) % 360 - 180


MIN_SPAN = 25.0
"""Degrees of longitude, as squeezed."""

MARGIN = 0.15
"""Of the span, on each side."""


def _land_image(projection: _Projection, frame: _Frame) -> Image:
    """The land in gray, with the borders between countries left white, on a
    sheet of its own to be dithered."""
    from PIL import Image, ImageDraw

    land_image = Image.new("L", (frame.w, frame.h), 255)
    land_draw = ImageDraw.Draw(land_image)
    world = land()
    for outline in _within(projection, frame, world.outlines):
        land_draw.polygon(outline, fill=LAND)
    for border in _within(projection, frame, world.borders):
        land_draw.line(border, fill=255, width=1)
    return land_image


def _within(
    projection: _Projection,
    frame: _Frame,
    lines: Iterable[tuple[tuple[float, float], ...]],
) -> Iterable[list[tuple[float, float]]]:
    """Each line projected, passing over those wholly off the frame."""
    for line in lines:
        points = projection.line(line)
        xs = [x for x, _ in points]
        ys = [y for _, y in points]
        if max(xs) < 0 or min(xs) > frame.w or max(ys) < 0 or min(ys) > frame.h:
            continue
        yield points


def _draw_dot(draw: ImageDraw, xy: tuple[float, float], r: int) -> None:
    x, y = xy
    edged = r + _EDGE
    draw.ellipse((x - edged, y - edged, x + edged, y + edged), fill=255)
    draw.ellipse((x - r, y - r, x + r, y + r), fill=0)


def _draw_house(draw: ImageDraw, xy: tuple[float, float], r: int) -> None:
    draw.polygon(_house(xy, r + _EDGE), fill=255)
    draw.polygon(_house(xy, r), fill=0)


_EDGE = 1
"""The white around every mark, so marks that overlap stay apart."""


def _house(xy: tuple[float, float], r: int) -> list[tuple[float, float]]:
    """A square under a roof, centered on the point, ``r`` from it each way."""
    x, y = xy
    eaves = y - r / 4
    return [(x, y - r), (x + r, eaves), (x + r, y + r), (x - r, y + r), (x - r, eaves)]
