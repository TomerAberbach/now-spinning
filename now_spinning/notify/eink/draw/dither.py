"""Grays the panel cannot drive, made of the ones it can."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ..panel import GRAY_SHADES

if TYPE_CHECKING:
    from PIL.Image import Image


def ordered(image: Image, *, grayscale: bool) -> Image:
    """``image`` in the shades the frame holds, each pixel the lighter or the
    darker of the two shades around it by a 4×4 Bayer pattern. A flat area
    keeps a regular texture, which a small cell needs to read as one shade."""
    from PIL import Image

    shades = np.array(_shades(grayscale), dtype=np.float64)
    pixels = np.asarray(image.convert("L"), dtype=np.float64)
    upper = np.clip(np.searchsorted(shades, pixels), 1, len(shades) - 1)
    darker, lighter = shades[upper - 1], shades[upper]
    share = (pixels - darker) / (lighter - darker)
    rows, columns = np.indices(pixels.shape)
    threshold = (_BAYER[rows % 4, columns % 4] + 0.5) / 16
    out = np.where(share >= threshold, lighter, darker)
    return Image.fromarray(out.astype(np.uint8), mode="L")


def nearest(image: Image, *, grayscale: bool) -> Image:
    """``image`` in the shades the frame holds, each pixel the nearest. A
    line's soft edge stays a line, where a pattern would scatter it into
    stray dots."""
    shades = _shades(grayscale)
    return image.convert("L").point(
        [min(shades, key=lambda shade: abs(shade - value)) for value in range(256)]
    )


_BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]])


def _shades(grayscale: bool) -> tuple[int, ...]:
    return GRAY_SHADES if grayscale else (GRAY_SHADES[0], GRAY_SHADES[-1])
