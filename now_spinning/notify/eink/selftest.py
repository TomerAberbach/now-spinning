from __future__ import annotations

from typing import TYPE_CHECKING

from ...config import DEFAULT_CONFIG_NAME, EinkConfig
from .panel import GRAY_LEVELS, MID_GRAY, open_panel
from .render import FrameRenderer
from .screen import CardScreen, TrackProgress

if TYPE_CHECKING:
    import argparse

    from PIL.Image import Image


def selftest(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    config = _eink_config(args.config, args.driver)
    if config is None:
        return 2

    panel = open_panel(config)
    if panel is None:
        print(
            f"Could not open the panel (driver {config.driver}). "
            "Check the driver name, the wiring, and that SPI is enabled."
        )
        return 1
    print(f"Panel initialized: {panel.width}x{panel.height}")

    if args.clear:
        panel.deep_clean()
        print("Deep-cleaned the panel — it should now be blank and ghost-free.")
        return 0

    # Sleep, not close: close blanks the panel.
    if args.gray:
        panel.render_full(_ramp(panel.width, panel.height))
        panel.sleep()
        print(
            "Drew a four-step ramp, labelled 0 to 3 left to right. It should "
            "darken to the right, in four distinct steps. If steps 1 and 2 are "
            "swapped, flip _GRAY_NEW/_GRAY_OLD in panel.py."
        )
    else:
        panel.render_full(_test_frame(config, panel.width, panel.height))
        panel.sleep()
        print("Drew a test frame — check the panel.")
    print("It stays up until something else draws; --clear blanks it.")
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m now_spinning.notify.eink",
        description="Draw a test frame to the configured e-ink panel.",
    )
    parser.add_argument("-c", "--config", default=DEFAULT_CONFIG_NAME)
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


def _eink_config(path: str, driver: str | None) -> EinkConfig | None:
    """None where the config file is present and refused."""
    from pydantic import ValidationError

    from ...config import load_config

    try:
        config = load_config(path).eink
    except FileNotFoundError:
        print(f"No {path}; using default e-ink settings")
        config = EinkConfig()
    except ValidationError as error:
        print(f"{path} is invalid:\n{error}")
        return None
    if driver:
        config = config.model_copy(update={"driver": driver})
    return config


def _ramp(width: int, height: int) -> Image:
    from PIL import Image, ImageDraw, ImageFont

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
            fill=0 if level >= MID_GRAY else 255,
            anchor="mm",
        )
    return image


def _test_frame(config: EinkConfig, width: int, height: int) -> Image:
    return (
        FrameRenderer(width, height, config=config).frame(_SELFTEST_CARD_SCREEN).image
    )


_SELFTEST_CARD_SCREEN = CardScreen(
    title="If you can read this, the panel works",
    artist="Now Spinning",
    album="Panel self-test",
    side="A",
    number="1",
    progress=TrackProgress(90_000, 240_000),
    next_track="Set [eink] driver to match your panel",
)
