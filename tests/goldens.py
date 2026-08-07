"""Committed-PNG comparison shared by the e-ink image snapshot tests.

A golden is stale three ways: a rendered screen no longer matches its PNG, a
committed PNG is no longer rendered at all, and a screen has no PNG. All three
fail, and ``UPDATE_SNAPSHOTS=1`` is what writes, prunes, or adds one. Nothing
is written by a run that was only asked to check, so a change that renames
screens reports what it broke rather than quietly committing a new set beside
the old.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

import numpy as np
from PIL import Image

from now_spinning.notify.eink.typeset import shaping_available

UPDATE = os.environ.get("UPDATE_SNAPSHOTS") == "1"
TOLERANCE = 0.005  # fraction of pixels allowed to differ (font rasterisation)


def _diff_fraction(a: Image.Image, b: Image.Image) -> float:
    if a.size != b.size:
        return 1.0
    return float((np.asarray(a.convert("L")) != np.asarray(b.convert("L"))).mean())


def compare(out_dir: Path, screens: Iterable[tuple[str, Image.Image]]) -> list[str]:
    """Check ``(label, image)`` pairs against ``out_dir``; return what's stale."""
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
            # Written only on request. A run that saved one it had not seen
            # would leave a screen nobody reviewed looking like a committed
            # golden, and a change that renames screens writes a whole set of
            # them while the failure it reports names the old ones.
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
