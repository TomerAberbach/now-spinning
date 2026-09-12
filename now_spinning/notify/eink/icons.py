"""The bundled artwork, drawn as one-bit silhouettes."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from .display import MID_GRAY

if TYPE_CHECKING:
    from PIL.Image import Image

_IMAGE_DIR = Path(__file__).parent / "images"
ICON_RECORD = "vinyl-record.png"  # a bare disc: playing, and every other state
ICON_SLEEVE = "vinyl-sleeve.png"  # disc half out of its sleeve: needle down


@cache
def _icon(name: str) -> Image:
    """An icon's artwork as RGBA, black on transparent, trimmed of any margin."""
    from PIL import Image

    image = Image.open(_IMAGE_DIR / name).convert("RGBA")
    ink = image.getbbox()
    return image.crop(ink) if ink is not None else image


def _threshold(alpha: int) -> int:
    return 255 if alpha >= MID_GRAY else 0


def paste_icon(image: Image, name: str, cx: int, cy: int, height: int) -> None:
    """Draw an icon in black, ``height`` tall and centered on ``(cx, cy)``.

    Height rather than a bounding box: the icons differ in aspect (the sleeve is
    half again as wide as the disc), and matching their heights is what gives
    them the same weight on screen.
    """
    from PIL import Image

    icon = _icon(name)
    size = (max(1, round(icon.width * height / icon.height)), max(1, height))
    scaled = icon.resize(size, Image.Resampling.LANCZOS)
    # The artwork is black on transparent, so alpha is its silhouette. A panel
    # showing gray takes it as it is, and the disc's curves come out as smooth
    # as the type beside them; a bilevel one has to threshold it, since there
    # the alternative is a dithered edge.
    mask = scaled.getchannel("A")
    if image.mode != "L":
        mask = mask.point(_threshold, mode="1")
    image.paste(0, (cx - size[0] // 2, cy - size[1] // 2), mask)
