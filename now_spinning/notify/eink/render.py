from __future__ import annotations

import io
import random
from typing import TYPE_CHECKING, NamedTuple

from ...config import EinkConfig
from .draw.typeset import Typesetter
from .panel import GRAY_SHADES, MID_GRAY, Strip
from .screen import (
    BlankScreen,
    CardScreen,
    ClockScreen,
    CollectionScreen,
    ConnectionsScreen,
    DecadesScreen,
    DistanceScreen,
    Drawable,
    GenresScreen,
    ListeningScreen,
    MostPlayedScreen,
    OriginsScreen,
    StatusScreen,
    TraceScreen,
)
from .screens.card import draw_card
from .screens.clock import draw_clock
from .screens.collection import draw_collection
from .screens.connections import draw_connections
from .screens.decades import draw_decades
from .screens.distance import draw_distance
from .screens.genres import draw_genres
from .screens.listening import draw_listening
from .screens.most_played import draw_most_played
from .screens.origins import draw_origins
from .screens.status import draw_status
from .screens.trace import draw_trace

if TYPE_CHECKING:
    from PIL.Image import Image


class Frame(NamedTuple):
    image: Image
    strip: Strip | None

    def png(self) -> bytes:
        png = io.BytesIO()
        self.image.save(png, "PNG")
        return png.getvalue()


class FrameRenderer:
    def __init__(
        self,
        width: int,
        height: int,
        *,
        config: EinkConfig,
        rng: random.Random | None = None,
    ):
        self._typesetter = Typesetter(width, height)
        self._config = config
        self._rng = rng or random.Random()

    @property
    def bar_px(self) -> int:
        return self._typesetter.inner_w

    def frame(self, screen: Drawable) -> Frame:
        from PIL import Image, ImageDraw

        gray = self._config.grayscale
        mode, paper = ("L", 255) if gray else ("1", 1)
        image = Image.new(
            mode, (self._typesetter.width, self._typesetter.height), paper
        )
        draw = ImageDraw.Draw(image)
        strip = None
        match screen:
            case CardScreen():
                strip = draw_card(self._typesetter, image, draw, screen)
            case StatusScreen():
                draw_status(self._typesetter, image, draw, screen, self._rng)
            case ListeningScreen():
                draw_listening(self._typesetter, image, draw, screen, grayscale=gray)
            case DistanceScreen():
                draw_distance(self._typesetter, image, draw, screen)
            case TraceScreen():
                draw_trace(self._typesetter, image, draw, screen, grayscale=gray)
            case ClockScreen():
                draw_clock(self._typesetter, image, draw, screen, grayscale=gray)
            case GenresScreen():
                draw_genres(self._typesetter, image, draw, screen, grayscale=gray)
            case MostPlayedScreen():
                draw_most_played(self._typesetter, image, draw, screen, grayscale=gray)
            case ConnectionsScreen():
                draw_connections(self._typesetter, image, draw, screen, grayscale=gray)
            case CollectionScreen():
                draw_collection(self._typesetter, image, draw, screen, grayscale=gray)
            case DecadesScreen():
                draw_decades(self._typesetter, image, draw, screen, grayscale=gray)
            case OriginsScreen():
                draw_origins(self._typesetter, image, draw, screen, grayscale=gray)
            case BlankScreen():
                pass
        if gray:
            _quantize(image)
            if strip is not None:
                _flatten(image, strip)
        return Frame(image, strip)


def _quantize(image: Image) -> None:
    step = 256 // len(GRAY_SHADES)
    image.paste(image.point([GRAY_SHADES[value // step] for value in range(256)]))


def _flatten(image: Image, strip: Strip) -> None:
    box = strip.crop(image.width)
    strip_image = image.crop(box)
    flat_image = strip_image.point([0 if v < MID_GRAY else 255 for v in range(256)])
    image.paste(flat_image, box)
