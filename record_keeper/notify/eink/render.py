"""One frame per event: the now-playing card, or a status screen."""

from __future__ import annotations

import random
from typing import NamedTuple

from ...config import EinkConfig
from .playing import draw_card
from .screen import Blank, Card, Drawable, Status
from .status import draw_status
from .typeset import Typesetter


class Frame(NamedTuple):
    image: object  # PIL.Image
    # Full-width band of the progress bar + times, partial-refreshable on its
    # own, or None when the frame has no advancing region.
    progress: tuple[int, int, int, int] | None


class Renderer:
    """Draws a one-bit frame for a playback event."""

    def __init__(
        self,
        width: int,
        height: int,
        *,
        config: EinkConfig,
        rng: random.Random | None = None,
    ):
        self._typeset = Typesetter(width, height, config=config)
        self._rng = rng or random.Random()

    def frame(self, screen: Drawable) -> Frame:
        from PIL import Image, ImageDraw

        image = Image.new(
            "1", (self._typeset.width, self._typeset.height), 1
        )  # 1 == white
        draw = ImageDraw.Draw(image)
        match screen:
            case Card():
                return Frame(image, draw_card(self._typeset, image, draw, screen))
            case Status():
                draw_status(self._typeset, image, draw, screen, self._rng)
            case Blank():
                pass  # nothing to draw: a white panel has nothing to retain
        return Frame(image, None)
