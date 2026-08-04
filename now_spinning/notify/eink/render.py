"""One frame per event: the now-playing card, or a status screen."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from ...config import EinkConfig
from .display import Strip
from .playing import draw_card
from .screen import Blank, Card, Drawable, Status
from .status import draw_status
from .typeset import Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image

# The four gray levels a frame is quantized to, evenly spaced so a level's byte
# value is its index times 85 and ``value >> 6`` recovers the index.
GRAY_LEVELS = (0, 85, 170, 255)

# Above this a gray counts as paper when the progress strip is flattened.
_STRIP_THRESHOLD = 128


class Frame(NamedTuple):
    image: Image
    # The progress bar's rows, refreshable on their own, or None when the
    # frame has no advancing region.
    progress: Strip | None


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
                pass  # nothing to draw: a white panel has nothing to retain
        if gray:
            _quantize(image)
            if strip is not None:
                _flatten(image, strip)
        return Frame(image, strip)


def _quantize(image: Image) -> None:
    """Snap antialiased coverage to the panel's four levels, in place."""
    step = 256 // len(GRAY_LEVELS)
    image.paste(image.point([GRAY_LEVELS[value // step] for value in range(256)]))


def _flatten(image: Image, strip: Strip) -> None:
    """Reduce the progress strip to pure black and white, in place.

    The strip is the one region a partial refresh writes, and a partial write
    goes into a single RAM bank under the bilevel waveform. A gray there needs
    both banks to disagree, which that waveform would resolve as a change and
    drive to black or white anyway — so the strip is flattened while it is still
    being composed, and what the panel retains is what the next partial expects.
    """
    box = strip.crop(image.width)
    region = image.crop(box)
    flat = region.point([0 if v < _STRIP_THRESHOLD else 255 for v in range(256)])
    image.paste(flat, box)
