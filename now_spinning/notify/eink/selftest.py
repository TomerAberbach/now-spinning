from __future__ import annotations

import sys
from dataclasses import replace
from typing import TYPE_CHECKING

from ...config import EinkConfig
from ...panel_pattern import PanelPattern
from .panel import GRAY_SHADES, MID_GRAY, Panel, open_panel
from .render import FrameRenderer
from .screen import CardScreen, TrackProgress

if TYPE_CHECKING:
    from PIL.Image import Image


def selftest(config: EinkConfig, pattern: PanelPattern) -> int:
    panel = open_panel(config)
    if panel is None:
        print(
            f"Could not open the panel (driver {config.driver}). Check the driver "
            "name, the wiring, and that SPI is enabled",
            file=sys.stderr,
        )
        return 1
    print(f"Opened the panel: {panel.width}x{panel.height}")

    match pattern:
        case PanelPattern.CLEAR:
            panel.deep_clean()
            print("Cleaned the panel. It is now blank")
            return 0
        case PanelPattern.BAR:
            if _paint_growing_bar(config, panel):
                print(
                    "Painted a card, then grew its bar twice. The whole bar, its "
                    "outline, and the text look about the same black"
                )
            else:
                print(
                    "Painted a card, but its bar cannot grow without a full refresh "
                    f"on this panel at rotate = {config.rotate}"
                )
        case PanelPattern.GRAYS:
            # Swapped middle shades mean _GRAY_NEW and _GRAY_OLD are swapped.
            panel.paint_full(_ramp(panel.width, panel.height))
            print(
                "Painted the four shades, numbered 0 to 3. They darken from left to "
                "right, in even steps"
            )
        case PanelPattern.FRAME:
            panel.paint_full(_test_frame(config, panel.width, panel.height))
            print("Painted a test frame")
    panel.sleep()
    print("It stays up until something else is painted. --clear blanks it")
    return 0


def _paint_growing_bar(config: EinkConfig, panel: Panel) -> bool:
    """Whether the bar grew through partial refreshes alone."""
    renderer = FrameRenderer(panel.width, panel.height, config=config)
    panel.paint_full(renderer.frame(_SELFTEST_CARD_SCREEN).image, grows=True)
    for grown_ms in (30_000, 60_000):
        progress = _SELFTEST_PROGRESS.advanced_by(grown_ms)
        frame = renderer.frame(replace(_SELFTEST_CARD_SCREEN, progress=progress))
        if frame.strip is None or not panel.paint_partial(frame.image, frame.strip):
            return False
    return True


def _ramp(width: int, height: int) -> Image:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=round(height * 0.06))
    step = width // len(GRAY_SHADES)
    for i, shade in enumerate(reversed(GRAY_SHADES)):
        draw.rectangle([i * step, 0, (i + 1) * step, height], fill=shade)
        draw.text(
            ((i + 0.5) * step, height * 0.5),
            str(i),
            font=font,
            fill=0 if shade >= MID_GRAY else 255,
            anchor="mm",
        )
    return image


def _test_frame(config: EinkConfig, width: int, height: int) -> Image:
    return (
        FrameRenderer(width, height, config=config).frame(_SELFTEST_CARD_SCREEN).image
    )


_SELFTEST_PROGRESS = TrackProgress(90_000, 240_000)

_SELFTEST_CARD_SCREEN = CardScreen(
    title="If you can read this, the panel works",
    artist="Now Spinning",
    release_title="Panel self-test",
    side="A",
    number="1",
    progress=_SELFTEST_PROGRESS,
    up_next="Set [eink] driver to match your panel",
)
