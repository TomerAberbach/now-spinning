from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from ..panel import MID_GRAY

if TYPE_CHECKING:
    from PIL.Image import Image

ICON_RECORD = "vinyl-record.png"
ICON_SLEEVE = "vinyl-sleeve.png"


def paste_icon(image: Image, name: str, cx: int, cy: int, height: int) -> None:
    from PIL import Image

    icon_image = _icon(name)
    size = (
        max(1, round(icon_image.width * height / icon_image.height)),
        max(1, height),
    )
    scaled_image = icon_image.resize(size, Image.Resampling.LANCZOS)
    mask_image = scaled_image.getchannel("A")
    # Pasted through a soft mask, a "1" image dithers the edge.
    if image.mode != "L":
        mask_image = mask_image.point(_threshold, mode="1")
    image.paste(0, (cx - size[0] // 2, cy - size[1] // 2), mask_image)


@cache
def _icon(name: str) -> Image:
    from PIL import Image

    image = Image.open(_IMAGE_DIR / name).convert("RGBA")
    ink = image.getbbox()
    return image.crop(ink) if ink is not None else image


_IMAGE_DIR = Path(__file__).parent / "images"


def _threshold(alpha: int) -> int:
    return 255 if alpha >= MID_GRAY else 0
