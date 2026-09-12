from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from ...config import EinkConfig
from .display import GRAY_LEVELS, MID_GRAY, Strip
from .playing import draw_card
from .screen import Blank, Card, Drawable, Status
from .status import draw_status
from .typeset import Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image


class Frame(NamedTuple):
    image: Image
    strip: Strip | None


class Renderer:
    def __init__(
        self,
        width: int,
        height: int,
        *,
        config: EinkConfig,
        rng: random.Random | None = None,
    ):
        self._typeset = Typesetter(width, height)
        self._config = config
        self._rng = rng or random.Random()

    def frame(self, screen: Drawable) -> Frame:
        from PIL import Image, ImageDraw

        gray = self._config.grayscale
        mode, paper = ("L", 255) if gray else ("1", 1)
        image = Image.new(mode, (self._typeset.width, self._typeset.height), paper)
        draw = ImageDraw.Draw(image)
        strip = None
        match screen:
            case Card():
                strip = draw_card(self._typeset, image, draw, screen)
            case Status():
                draw_status(self._typeset, image, draw, screen, self._rng)
            case Blank():
                pass
        if gray:
            _quantize(image)
            if strip is not None:
                _flatten(image, strip)
        return Frame(image, strip)


def _quantize(image: Image) -> None:
    step = 256 // len(GRAY_LEVELS)
    image.paste(image.point([GRAY_LEVELS[value // step] for value in range(256)]))


def _flatten(image: Image, strip: Strip) -> None:
    box = strip.crop(image.width)
    region = image.crop(box)
    flat = region.point([0 if v < MID_GRAY else 255 for v in range(256)])
    image.paste(flat, box)
