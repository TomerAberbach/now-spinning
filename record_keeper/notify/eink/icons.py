"""The bundled artwork, drawn as one-bit silhouettes."""

from __future__ import annotations

from functools import cache
from pathlib import Path

_IMAGE_DIR = Path(__file__).parent / "images"
ICON_RECORD = "vinyl-record.png"  # a bare disc: playing, and every other state
ICON_SLEEVE = "vinyl-sleeve.png"  # disc half out of its sleeve: needle down


@cache
def _icon(name: str):
    """An icon's artwork as RGBA, black on transparent, trimmed of any margin."""
    from PIL import Image

    image = Image.open(_IMAGE_DIR / name).convert("RGBA")
    return image.crop(image.getbbox())


def paste_icon(image, name: str, cx: int, cy: int, height: int) -> None:
    """Draw an icon in black, ``height`` tall and centered on ``(cx, cy)``.

    Height rather than a bounding box: the icons differ in aspect (the sleeve is
    half again as wide as the disc), and matching their heights is what makes
    them carry the same weight on screen.
    """
    from PIL import Image

    icon = _icon(name)
    size = (max(1, round(icon.width * height / icon.height)), max(1, height))
    scaled = icon.resize(size, Image.LANCZOS)
    # The artwork is black on transparent, so alpha is its silhouette; threshold
    # it to a hard 1-bit mask rather than letting antialiased edges dither.
    mask = scaled.getchannel("A").point(lambda v: 255 if v >= 128 else 0, mode="1")
    image.paste(0, (cx - size[0] // 2, cy - size[1] // 2), mask)
