"""The sheets a screen draws grays and fine lines on before they reach the
frame, each set into the shades the panel holds a way that suits what is on
it."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from .dither import nearest, ordered

if TYPE_CHECKING:
    from PIL.Image import Image
    from PIL.ImageDraw import ImageDraw

    _Point = tuple[float, float]
    _Box = tuple[float, float, float, float]


class FillSheet:
    """Grays drawn on a white sheet of their own and dithered into the
    frame's shades when pasted, so the type set around them keeps its
    antialiasing. A flat area keeps a regular texture."""

    def __init__(self, image: Image):
        from PIL import ImageDraw

        self._image = image
        self._draw: ImageDraw = ImageDraw.Draw(image)

    @classmethod
    def blank(cls, w: int, h: int) -> FillSheet:
        from PIL import Image

        return cls(Image.new("L", (w, h), 255))

    def rectangle(
        self,
        box: _Box,
        *,
        fill: int | None = None,
        outline: int | None = None,
        width: int = 1,
    ) -> None:
        self._draw.rectangle(box, fill=fill, outline=outline, width=width)

    def polygon(self, points: Sequence[_Point], *, fill: int) -> None:
        self._draw.polygon(points, fill=fill)

    def line(self, points: Sequence[_Point], *, fill: int, width: int) -> None:
        self._draw.line(points, fill=fill, width=width)

    def paste(self, onto: Image, xy: tuple[int, int], *, bilevel: bool = False) -> None:
        """``bilevel`` dithers in black and white alone, even onto a gray
        frame."""
        grayscale = onto.mode == "L" and not bilevel
        onto.paste(ordered(self._image, grayscale=grayscale), xy)


class LineSheet:
    """Lines drawn four times larger and shrunk by averaging, so a
    curve is smooth, then set each pixel to the nearest of the frame's shades
    when pasted, because a pattern dithered from a soft edge scatters into
    stray dots. Coordinates are the frame's."""

    _SUPERSAMPLE = 4

    def __init__(self, w: int, h: int):
        from PIL import Image, ImageDraw

        self.w = w
        self.h = h
        self._image = Image.new(
            "L", (w * self._SUPERSAMPLE, h * self._SUPERSAMPLE), 255
        )
        self._draw = ImageDraw.Draw(self._image)

    @property
    def right(self) -> float:
        """Where a line drawn to the right edge ends: the last of the fine
        pixels the lines are drawn in."""
        return self.w - 1 / self._SUPERSAMPLE

    def line(self, points: Sequence[_Point], *, fill: int, width: float) -> None:
        self._draw.line(
            self._scaled(points), fill=fill, width=self._px(width), joint="curve"
        )

    def polygon(self, points: Sequence[_Point], *, fill: int) -> None:
        self._draw.polygon(self._scaled(points), fill=fill)

    def ellipse(self, box: _Box, *, fill: int) -> None:
        self._draw.ellipse(self._scaled_box(box), fill=fill)

    def arc(
        self, box: _Box, start: float, end: float, *, fill: int, width: float
    ) -> None:
        self._draw.arc(
            self._scaled_box(box),
            start=start,
            end=end,
            fill=fill,
            width=self._px(width),
        )

    def paste(self, onto: Image, xy: tuple[int, int]) -> None:
        from PIL import Image

        shrunk = self._image.resize((self.w, self.h), Image.Resampling.BOX)
        onto.paste(nearest(shrunk, grayscale=onto.mode == "L"), xy)

    def _scaled(self, points: Sequence[_Point]) -> list[_Point]:
        return [(x * self._SUPERSAMPLE, y * self._SUPERSAMPLE) for x, y in points]

    def _scaled_box(self, box: _Box) -> _Box:
        left, top, right, bottom = box
        return (
            left * self._SUPERSAMPLE,
            top * self._SUPERSAMPLE,
            right * self._SUPERSAMPLE,
            bottom * self._SUPERSAMPLE,
        )

    def _px(self, width: float) -> int:
        return round(width * self._SUPERSAMPLE)
