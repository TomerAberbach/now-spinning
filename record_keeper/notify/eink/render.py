"""One frame per event: the now-playing card, or a status screen."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING, NamedTuple

from ...config import EinkConfig
from .playing import draw_card
from .screen import Blank, Card, Drawable, Status
from .status import draw_status
from .typeset import Typesetter

if TYPE_CHECKING:
    from PIL.Image import Image

# The four gray levels a frame is quantized to, evenly spaced so a level's byte
# value is its index times 85 and ``value >> 6`` recovers the index.
GRAY_LEVELS = (0, 85, 170, 255)

# Above this a gray counts as paper when the progress band is flattened.
_BAND_THRESHOLD = 128


class Frame(NamedTuple):
    image: Image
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
        self._config = config
        self._rng = rng or random.Random()

    def frame(self, screen: Drawable) -> Frame:
        from PIL import Image, ImageDraw

        gray = self._config.grayscale
        mode, paper = ("L", 255) if gray else ("1", 1)
        image = Image.new(mode, (self._typeset.width, self._typeset.height), paper)
        draw = ImageDraw.Draw(image)
        band = None
        match screen:
            case Card():
                band = draw_card(self._typeset, image, draw, screen)
            case Status():
                draw_status(self._typeset, image, draw, screen, self._rng)
            case Blank():
                pass  # nothing to draw: a white panel has nothing to retain
        if gray:
            _quantize(image)
            if band is not None:
                _flatten(image, band)
        return Frame(image, band)


def _quantize(image: Image) -> None:
    """Snap antialiased coverage to the panel's four levels, in place."""
    step = 256 // len(GRAY_LEVELS)
    image.paste(image.point([GRAY_LEVELS[value // step] for value in range(256)]))


def _flatten(image: Image, band: tuple[int, int, int, int]) -> None:
    """Reduce the progress band to pure black and white, in place.

    The band is the one region a partial refresh writes, and a partial write
    goes into a single RAM bank under the bilevel waveform. A gray there needs
    both banks to disagree, which that waveform would resolve as a change and
    drive to black or white anyway — so the band is flattened while it is still
    being composed, and what the panel retains is what the next partial expects.
    """
    strip = image.crop(band)
    image.paste(
        strip.point([0 if v < _BAND_THRESHOLD else 255 for v in range(256)]), band
    )
