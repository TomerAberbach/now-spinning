"""Grays the panel cannot drive, made of the ones it can."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from .panel import GRAY_LEVELS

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


_BAYER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]])


def atkinson(image: Image) -> Image:
    """``image`` in black and white, the error of each pixel spread over its
    neighbours as the first Macintosh did (Atkinson). Only three quarters of
    the error is passed on, so a pale area comes out white and a dark one
    black, and the dots are left to the midtones. A pale area dithered in
    full is made of lone dots, which the panel draws faint and uneven."""
    from PIL import Image

    black, white = (float(level) for level in _levels(grayscale=False))
    middle = (black + white) / 2
    width, height = image.size
    padded = _padded(image)
    padded_width = padded.shape[1]
    # Plain lists: indexing a numpy array a pixel at a time is far slower.
    pixels: list[float] = padded.ravel().tolist()
    offsets = tuple(dy * padded_width + dx for dx, dy in _ATKINSON_SPREAD)
    for y in range(height):
        row = y * padded_width + _PAD_LEFT
        for at in range(row, row + width):
            old = pixels[at]
            new = black if old <= middle else white
            pixels[at] = new
            if share := (old - new) / 8:
                for offset in offsets:
                    pixels[at + offset] += share
    out = np.array(pixels).reshape(padded.shape)[_INSIDE].astype(np.uint8)
    return Image.fromarray(out, mode="L")


def _padded(image: Image) -> np.ndarray:
    """``image`` with a border as wide as the spread reaches, so every
    neighbour has a cell and no pixel needs a bounds check."""
    width, height = image.size
    padded = np.zeros((height + _PAD_BOTTOM, _PAD_LEFT + width + _PAD_RIGHT))
    padded[_INSIDE] = np.asarray(image.convert("L"))
    return padded


_ATKINSON_SPREAD = ((1, 0), (2, 0), (-1, 1), (0, 1), (1, 1), (0, 2))
"""Each takes an eighth of the error."""

_PAD_LEFT, _PAD_RIGHT, _PAD_BOTTOM = 1, 2, 2
"""As far as the spread reaches past the image."""

_INSIDE = (slice(None, -_PAD_BOTTOM), slice(_PAD_LEFT, -_PAD_RIGHT))


def _levels(grayscale: bool) -> tuple[int, ...]:
    return GRAY_LEVELS if grayscale else (GRAY_LEVELS[0], GRAY_LEVELS[-1])
