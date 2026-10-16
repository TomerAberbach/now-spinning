from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from PIL import Image

from now_spinning.notify.eink.draw.typeset import shaping_available


def compare(out_dir: Path, screens: Iterable[tuple[str, Image.Image]]) -> list[str]:
    if not shaping_available():
        raise RuntimeError(
            "Raqm is unavailable, so type is set unkerned and every golden would "
            "differ. Install fribidi (the libfribidi0 package on Linux) and run "
            "the tests through scripts/test, which locates it on macOS. Set "
            "FRIBIDI_LIB_DIR to the directory holding libfribidi.dylib where "
            "that search comes up empty."
        )
    current: set[str] = set()
    mismatched: list[str] = []
    for label, image in screens:
        name = f"{label}.png"
        current.add(name)
        path = out_dir / name
        if UPDATE:
            out_dir.mkdir(parents=True, exist_ok=True)
            image.save(path)
            continue
        if not path.exists():
            mismatched.append(f"{name} (no golden; none was written)")
            continue
        fraction = _diff_fraction(image, Image.open(path))
        if fraction > TOLERANCE:
            mismatched.append(f"{name} ({fraction:.2%} of pixels differ)")

    orphaned = sorted(
        path.name for path in out_dir.glob("*.png") if path.name not in current
    )
    if UPDATE:
        for name in orphaned:
            (out_dir / name).unlink()
        orphaned = []

    return mismatched + [f"{name} (no longer rendered)" for name in orphaned]


UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"


def _diff_fraction(image: Image.Image, other_image: Image.Image) -> float:
    if image.size != other_image.size:
        return 1.0
    return float(
        (np.asarray(image.convert("L")) != np.asarray(other_image.convert("L"))).mean()
    )


TOLERANCE = 0.005
"""Fraction of pixels, for font rasterization drift."""
