"""Grays the panel cannot drive, made of the ones it can."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ..panel import GRAY_LEVELS

if TYPE_CHECKING:
    from PIL.Image import Image


def ordered(image: Image, *, grayscale: bool) -> Image:
    """``image`` in the levels the frame holds, each pixel the lighter or the
    darker of the two levels around it by a 4×4 Bayer pattern. A flat area
    keeps a regular texture, which a small cell needs to read as one shade."""
    from PIL import Image

    levels = np.array(_levels(grayscale), dtype=np.float64)
    pixels = np.asarray(image.convert("L"), dtype=np.float64)
    upper = np.clip(np.searchsorted(levels, pixels), 1, len(levels) - 1)
    darker, lighter = levels[upper - 1], levels[upper]
    share = (pixels - darker) / (lighter - darker)
    rows, columns = np.indices(pixels.shape)
    threshold = (_BAYER[rows % 4, columns % 4] + 0.5) / 16
    out = np.where(share >= threshold, lighter, darker)
    return Image.fromarray(out.astype(np.uint8), mode="L")


def nearest(image: Image, *, grayscale: bool) -> Image:
    """``image`` in the levels the frame holds, each pixel the nearest. A
    line's soft edge stays a line, where a pattern would scatter it into
    stray dots."""
    from PIL import Image

    levels = np.array(_levels(grayscale), dtype=np.float64)
    pixels = np.asarray(image.convert("L"), dtype=np.float64)
    out = levels[np.abs(pixels[..., None] - levels).argmin(axis=-1)]
    return Image.fromarray(out.astype(np.uint8), mode="L")


_BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]])


def _levels(grayscale: bool) -> tuple[int, ...]:
    return GRAY_LEVELS if grayscale else (GRAY_LEVELS[0], GRAY_LEVELS[-1])
