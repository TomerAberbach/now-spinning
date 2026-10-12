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


def diffused(image: Image, *, grayscale: bool) -> Image:
    """``image`` in the levels the frame holds, the error of each pixel spread
    over its neighbours (Floyd–Steinberg). Keeps a photograph's detail where
    a pattern would hide it."""
    from PIL import Image

    gray_image = image.convert("L")
    if not grayscale:
        return gray_image.convert("1").convert("L")
    palette_image = Image.new("P", (1, 1))
    entries = [channel for level in GRAY_LEVELS for channel in (level,) * 3]
    # Padded with the last level, so no unused entry is nearer than a real one.
    palette_image.putpalette(entries + entries[-3:] * (256 - len(GRAY_LEVELS)))
    return (
        gray_image.convert("RGB")
        .quantize(palette=palette_image, dither=Image.Dither.FLOYDSTEINBERG)
        .convert("L")
    )


def _levels(grayscale: bool) -> tuple[int, ...]:
    return GRAY_LEVELS if grayscale else (GRAY_LEVELS[0], GRAY_LEVELS[-1])
