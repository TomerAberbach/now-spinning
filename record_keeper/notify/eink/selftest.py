"""``python -m record_keeper.notify.eink``: draw one test frame to the panel."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...config import EinkConfig
from .display import WaveshareDisplay
from .render import Renderer
from .screen import Card, Progress

if TYPE_CHECKING:
    import argparse

    from PIL.Image import Image

_SELFTEST_CARD = Card(
    title="If you can read this, the panel works",
    artist="Record Keeper",
    album="Display self-test",
    side="A",
    number="1",
    progress=Progress(90_000, 240_000),
    up_next="Set [eink] driver to match your panel",
)


def selftest(argv: list[str] | None = None) -> int:
    """Open the configured panel and draw one test frame; report what happened."""
    args = _parse_args(argv)
    config = _eink_config(args.config, args.driver)

    display = WaveshareDisplay.open(config.driver)
    if display is None:
        print(
            f"Could not open the panel (driver waveshare_epd.{config.driver}). "
            "Check the driver name, the wiring, and that SPI is enabled."
        )
        return 1
    print(f"Panel initialized: {display.width}x{display.height}")

    if args.clear:
        display.deep_clean()
        print("Deep-cleaned the panel — it should now be blank and ghost-free.")
        return 0

    # Sleep rather than close: the panel keeps showing what it was given, so
    # there is as long as it takes to look at it. `--clear` blanks it again.
    if args.gray:
        display.render_full(_ramp(display.width, display.height))
        display.sleep()
        print(
            "Drew a four-step ramp, labelled 0 to 3 left to right. It should "
            "darken to the right, in four distinct steps. If steps 1 and 2 are "
            "swapped, flip _GRAY_NEW/_GRAY_OLD in display.py."
        )
    else:
        display.render_full(_test_frame(config, display.width, display.height))
        display.sleep()
        print("Drew a test frame — check the panel.")
    print("It stays up until something else draws; --clear blanks it.")
    return 0


def _ramp(width: int, height: int) -> Image:
    """A labelled step wedge through the four gray levels, darkest last.

    The two middle levels are the pair whose order the driver never states: it
    lives in the panel's own lookup table, so only the panel can settle it.
    """
    from PIL import Image, ImageDraw, ImageFont

    from .render import GRAY_LEVELS

    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=round(height * 0.06))
    step = width // len(GRAY_LEVELS)
    for i, level in enumerate(reversed(GRAY_LEVELS)):
        draw.rectangle([i * step, 0, (i + 1) * step, height], fill=level)
        draw.text(
            ((i + 0.5) * step, height * 0.5),
            str(i),
            font=font,
            fill=0 if level > 128 else 255,
            anchor="mm",
        )
    return image


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m record_keeper.notify.eink",
        description="Draw a test frame to the configured e-ink panel.",
    )
    parser.add_argument("-c", "--config", default="config.toml")
    parser.add_argument("--driver", help="Override the [eink] driver module")
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Deep-clean retained ghosting (many black/white flushes) instead "
        "of drawing a test frame",
    )
    parser.add_argument(
        "--gray",
        action="store_true",
        help="Draw a four-step gray ramp instead of a test frame, to check the "
        "panel's level order",
    )
    return parser.parse_args(argv)


def _eink_config(path: str, driver: str | None) -> EinkConfig:
    """The [eink] settings, defaulted if there is no config file."""
    from ...config import load_config

    try:
        config = load_config(path).eink
    except FileNotFoundError:
        print(f"No {path}; using default e-ink settings")
        config = EinkConfig()
    if driver:
        config = config.model_copy(update={"driver": driver})
    return config


def _test_frame(config: EinkConfig, width: int, height: int) -> Image:
    """A now-playing card for the self-test track, in the panel's orientation."""
    if config.rotate in (90, 270):
        width, height = height, width
    image = Renderer(width, height, config=config).frame(_SELFTEST_CARD).image
    return image.rotate(config.rotate, expand=True) if config.rotate else image
