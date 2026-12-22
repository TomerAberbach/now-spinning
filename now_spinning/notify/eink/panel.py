"""The panel, and the rule it is driven under: it sleeps whenever it is not
refreshing. Per Waveshare's manual, a panel held powered between refreshes
sits in a high-voltage state that damages it. The image stays visible asleep.

https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual
"""

from __future__ import annotations

import contextlib
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Any

from ... import journal
from ...config import EinkConfig
from ...journal import entries

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from PIL.Image import Image

    # One shade index per pixel, row-major.
    Shades = NDArray[np.integer[Any]]

GRAY_SHADES = (0, 85, 170, 255)
"""Four shades spaced evenly over the byte, so a byte's top two bits are its shade."""
DARK_GRAY, LIGHT_GRAY = GRAY_SHADES[1:3]

_PAPER_SHADE = len(GRAY_SHADES) // 2
"""Shades below this flatten to ink, the rest to paper."""

_SHADE_BITS = 6
MID_GRAY = _PAPER_SHADE << _SHADE_BITS


@dataclass(frozen=True)
class Strip:
    """Rows a partial refresh may paint: full width, black and white only,
    and ink that only grows.

    A partial write goes into one RAM bank a row's stride at a time, the
    bilevel waveform reads a midtone there as a change to drive, and white to
    black is the one transition it resolves without a ghost.
    """

    top: int
    bottom: int

    def crop(self, width: int) -> tuple[int, int, int, int]:
        return (0, self.top, width, self.bottom)


class Panel(ABC):
    width: int
    height: int

    @abstractmethod
    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        """``grows`` where partial refreshes will add ink to the frame. A panel
        may leave the frame's black lighter than that ink until the first of
        them.

        A refresh that raises may leave the panel powered, and the next sleep
        powers it down."""

    @abstractmethod
    def paint_partial(self, image: Image, strip: Strip) -> bool:
        """Whether the strip alone was refreshed. A panel that cannot refresh
        in part paints the frame in full and answers False."""

    @abstractmethod
    def sleep(self) -> None:
        """Power down. The image stays visible, and the next refresh is full. A
        panel already asleep is left as it is."""

    def deep_clean(self) -> None:  # noqa: B027
        """Flush the ghosting a panel retains. A panel that retains none does
        nothing."""


def open_panel(config: EinkConfig) -> Panel | None:
    panel = WavesharePanel.open(config.driver)
    return None if panel is None else RotatedPanel(panel, config.rotate)


def _set_pin(pin: int, *options: str) -> bool:
    """False where no tool could set the pin."""
    for tool in _PIN_TOOLS:
        try:
            subprocess.run(
                [tool, "set", str(pin), *options],
                check=True,
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        return True
    return False


class _Controller(Enum):
    """What the panel's controller holds between calls."""

    ASLEEP = auto()
    """Unpowered with the SPI device closed, and the chip select parked when a pin
    tool can park it."""
    WOKEN = auto()
    """Powered since a sleep, with no full refresh completed: the first one owes the
    Clear the manual asks for after deep sleep."""
    FULL = auto()
    """Powered in full-refresh mode, or in a mode a refresh that raised left unknown."""
    ARMED = auto()
    """Powered with the partial waveform loaded and the banks written for the next
    partial refresh, differing only at the pixels it is to drive."""


class WavesharePanel(Panel):
    def __init__(
        self,
        epd: Any,
        epdconfig: Any,
        *,
        set_pin: Callable[..., bool] = _set_pin,
    ):
        self._epd = epd
        self._epdconfig = epdconfig
        self._set_pin = set_pin
        self.width: int = epd.width
        self.height: int = epd.height
        # The driver's Clear, display, and display_Base each end in this call.
        epd.TurnOnDisplay = self._refresh_at_room_temperature
        self._controller = _Controller.FULL
        cs_pin = getattr(epd, "cs_pin", None)
        self._cs_pin: int | None = cs_pin if isinstance(cs_pin, int) else None
        """None where the driver has no pin, or once a pin tool failed to park it."""

    @classmethod
    def open(cls, driver: str) -> WavesharePanel | None:
        try:
            import epaper  # pyright: ignore[reportMissingModuleSource]

            module = epaper.epaper(driver)
            epd = module.EPD()
        except Exception:
            journal.write(entries.EinkUnavailable(driver=driver))
            return None
        panel = cls(epd, module.epdconfig)
        try:
            epd.init()
        except Exception:
            journal.write(entries.EinkUnavailable(driver=driver))
            # init may have powered the module before it raised.
            panel.sleep()
            return None
        # The panel still shows what the last process left. Its first refresh
        # clears it, as after any sleep, rather than a clear here and another
        # before a large gray area.
        panel._controller = _Controller.WOKEN
        return panel

    def paint_partial(self, image: Image, strip: Strip) -> bool:
        if self._controller is not _Controller.ARMED:
            self.paint_full(image)
            return False
        y0, y1 = strip.top, strip.bottom
        buffer = _pack_mono(self._shades(image))
        self._wake_bus()
        # A partial that raises may leave the banks describing another frame, so
        # the next refresh must be full.
        self._controller = _Controller.FULL
        epd = self._epd
        stride = self.width // 8
        self._address_strip(y0, y1)
        epd.send_command(0x24)  # new-image RAM
        epd.send_data2(buffer[y0 * stride : y1 * stride])
        self._refresh_in_part(buffer)
        self._controller = _Controller.ARMED
        return True

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        shades = self._shades(image)
        self._wake_bus()
        if self._controller is _Controller.ARMED:
            # init loads the full waveform, so a refresh that raises past it
            # must not leave partials driving it.
            self._controller = _Controller.FULL
        self._epd.init()
        if _large_gray_area(shades):
            # A clear from the frame before leaves a trace of it that a large
            # midtone shows, because a gray is the shade least saturated by its
            # drive. Driven to black first, every pixel starts the gray refresh
            # from the same state.
            self._clear_through_black()
            self._controller = _Controller.FULL
        else:
            _white_border(self._epd)
            if self._controller is _Controller.WOKEN:
                # The manual: the first refresh after deep sleep may be unclean.
                # A white frame's own refresh is that clear.
                if not _all_white(shades):
                    self._epd.Clear()
                self._controller = _Controller.FULL
        # Only the midtones need the 4-gray waveform.
        if bool(_midtones(shades).any()):
            self._paint_gray(shades, grows=grows)
        else:
            # display_Base writes both banks: the base later partials compare to.
            self._epd.display_Base(_pack_mono(shades))
            self._arm_partials()
        self._controller = _Controller.ARMED

    def _refresh_at_room_temperature(self) -> None:
        """Refresh in full through the panel's own waveform for a warm room.

        The driver's refresh reads the panel's temperature sensor and takes the
        waveform stored for it. In a cool room that one flashes the panel about
        five times a second and lasts 3.5 s longer.
        """
        epd = self._epd
        epd.send_command(0x1A)  # temperature register, in sixteenths of a degree
        epd.send_data(_ROOM_TEMPERATURE_C)  # the top 8 of 12 bits: whole degrees
        epd.send_data(0x00)
        epd.send_command(0x22)  # update sequence
        epd.send_data(_REFRESH_WITHOUT_SENSOR)
        epd.send_command(0x20)  # run it
        epd.ReadBusy()

    def _clear_through_black(self) -> None:
        """Paint the panel black, then white.

        Call it on init's own border mode, before :func:`_white_border`. A held
        margin is never driven back from the black frame. Init's black-to-white
        row flashes it with the frame and leaves it at paper.
        """
        # No bit set: ink everywhere.
        self._epd.display(bytes(self.width // 8 * self.height))
        self._epd.Clear()

    def _shades(self, image: Image) -> Shades:
        if image.size != (self.width, self.height):
            raise ValueError(
                f"frame is {image.size[0]}x{image.size[1]}, "
                f"panel is {self.width}x{self.height}"
            )
        return shades_of(image)

    def _paint_gray(self, shades: Shades, *, grows: bool) -> None:
        """Paint through the 4-gray waveform, then re-arm partials on it.

        A partial refresh drives the whole panel, not the addressed rows, and
        holds a pixel only where both banks agree in the bilevel polarity.
        The 4-gray pair has the opposite polarity, so left as written, paper
        (0, 0) reads as black holding black and is driven dark on the first
        tick. So both banks are rewritten in the bilevel polarity, and the
        partial waveform's held rows are zeroed, or the stock drive on an
        "unchanged" pixel would flatten every gray.
        """
        import numpy as np

        dark_gray, paper = 1, len(GRAY_SHADES) - 1
        holding_lut = _holding_lut(self._epd)
        gray_shades = shades
        if holding_lut is not None and not grows:
            # A dither of black and paper fades every shade the 4-gray waveform
            # paints, so _refresh_in_part adds it instead. Black joined to a
            # midtone is type, which would show as a hollow outline until then.
            gray_shades = np.where(_black_apart_from_gray(shades), paper, shades)
        new, old = _pack_gray(gray_shades)
        self._epd.init_4GRAY()
        _white_border(self._epd)
        self._epd.send_command(0x24)  # new-image RAM
        self._epd.send_data2(new)
        self._epd.send_command(0x26)  # old-image RAM
        self._epd.send_data2(old)
        self._epd.TurnOnDisplay_4GRAY()
        self._arm_partials()
        flattened = _pack_mono(shades)
        if holding_lut is None:
            self._write_banks(flattened, flattened)
            return
        # init_Part loads the stock table, so this must follow it.
        self._epd.Lut(holding_lut)
        # The 4-gray waveform leaves black lighter than the partial one does. With
        # paper under the black pixels alone, the next partial refresh drives them
        # to ink with the ink it adds. Black that the 4-gray waveform painted too
        # ends a trace darker than the added ink.
        paper_under_black = np.packbits(shades != dark_gray, axis=1).tobytes()
        self._write_banks(flattened, paper_under_black)
        if not grows:
            self._refresh_in_part(flattened)

    def _refresh_in_part(self, frame: bytes) -> None:
        """Drive the pixels the banks differ at, then leave both holding ``frame``."""
        self._epd.TurnOnDisplay_Part()
        # The old bank may still hold paper under ink this refresh drove, and a
        # controller that swaps its banks after a partial would take that paper
        # for the next frame and erase the ink.
        self._write_banks(frame, frame)

    def _write_banks(self, new: bytes, old: bytes) -> None:
        """Both banks, whole, RAM only."""
        for command, bank in ((0x24, new), (0x26, old)):  # new-image, old-image RAM
            self._address_strip(0, self.height)
            self._epd.send_command(command)
            self._epd.send_data2(bank)

    def _arm_partials(self) -> None:
        self._epd.init_Part()
        _white_border(self._epd)

    def _address_strip(self, y0: int, y1: int) -> None:
        """Point the RAM window and cursor at rows ``y0`` to ``y1``.

        Not the driver's display_Partial: it masks the address high byte with
        0x01, so a row at or past 512 lands 512 rows up. The window is set
        with the full high byte, as the driver's own init() sets it.
        """
        epd = self._epd
        x_end, y_end = self.width - 1, y1 - 1
        epd.send_command(0x44)  # RAM X start/end
        epd.send_data(0x00)
        epd.send_data(0x00)
        epd.send_data(x_end & 0xFF)
        epd.send_data((x_end >> 8) & 0xFF)
        epd.send_command(0x45)  # RAM Y start/end
        epd.send_data(y0 & 0xFF)
        epd.send_data((y0 >> 8) & 0xFF)
        epd.send_data(y_end & 0xFF)
        epd.send_data((y_end >> 8) & 0xFF)
        epd.send_command(0x4E)  # X cursor
        epd.send_data(0x00)
        epd.send_data(0x00)
        epd.send_command(0x4F)  # Y cursor
        epd.send_data(y0 & 0xFF)
        epd.send_data((y0 >> 8) & 0xFF)

    def deep_clean(self) -> None:
        self._wake_bus()
        try:
            self._epd.init()
            for _ in range(_DEEP_CLEAN_CYCLES):
                self._clear_through_black()
        finally:
            self.sleep()

    def _wake_bus(self) -> None:
        """Reopen the SPI device and hand the chip select back to it.

        The driver's sleep ends in module_exit, which closes the SPI device
        and cuts the module's power pin, and no later init() reopens either.
        A parked chip select is an ordinary output the SPI controller cannot
        assert, so it goes back to its alt function rather than to a level.
        A wake that raises cuts the power again and leaves the panel asleep,
        so the next refresh retries it from the start.
        """
        if self._controller is not _Controller.ASLEEP:
            return
        try:
            self._epdconfig.module_init()
            if self._cs_pin is not None and not self._set_pin(self._cs_pin, _CS_ALT):
                raise ChipSelectStillParked(self._cs_pin)
        except BaseException:
            with contextlib.suppress(Exception):
                self._epdconfig.module_exit()
            raise
        self._controller = _Controller.WOKEN

    def sleep(self) -> None:
        if self._controller is _Controller.ASLEEP:
            return
        try:
            self._epd.sleep()
        except Exception as error:
            journal.write(entries.EinkPanelFailed.of(error, action="sleep"))
        # Asleep even when sleep raised: a sleep that failed part-way is a bus
        # already gone, and reopening it is what recovers.
        self._controller = _Controller.ASLEEP
        self._park_cs()

    def _park_cs(self) -> None:
        """Hold the chip select low while the panel is unpowered.

        Sleep cuts the panel's supply, and the SPI driver leaves its chip
        select high. That 3.3V flows through the pin's protection diode into
        the supply rail and half-powers the controller, and the screen drifts
        to a mottled gray over the following minutes.
        """
        if self._cs_pin is None:
            return
        if not self._set_pin(self._cs_pin, "op", "dl"):
            self._cs_pin = None
            journal.write(entries.EinkCsUnparkable())


class ChipSelectStillParked(RuntimeError):
    def __init__(self, pin: int):
        super().__init__(f"GPIO {pin} could not be handed back to the SPI controller")


def _large_gray_area(shades: Shades) -> bool:
    return bool(_midtones(shades).mean() > _LARGE_GRAY_SHARE)


def _midtones(shades: Shades) -> NDArray[np.bool_]:
    # Shades 1 and 2 are the midtones.
    return shades % 3 != 0


def _black_apart_from_gray(shades: Shades) -> NDArray[np.bool_]:
    """The black pixels that no run of black pixels joins to a midtone."""
    black = shades == 0
    joined = black & _with_neighbors(_midtones(shades))
    while True:
        # A whole run at a time, because a pixel at a time takes hundreds of
        # passes over a large shape.
        grown = _along_rows(black, black & _with_neighbors(joined))
        grown = _along_rows(black.T, grown.T).T
        if grown.sum() == joined.sum():
            return black & ~joined
        joined = grown


def _along_rows(
    black: NDArray[np.bool_], joined: NDArray[np.bool_]
) -> NDArray[np.bool_]:
    """Every horizontal run of ``black`` with a ``joined`` pixel in it."""
    import numpy as np

    starts = black.copy()
    starts[:, 1:] &= ~black[:, :-1]
    run = np.cumsum(starts).reshape(black.shape)
    run_joined = np.zeros(run[-1, -1] + 1, dtype=np.bool_)
    run_joined[run[joined]] = True
    return black & run_joined[run]


def _with_neighbors(pixels: NDArray[np.bool_]) -> NDArray[np.bool_]:
    """``pixels`` and the eight around each."""
    columns = pixels.copy()
    columns[1:] |= pixels[:-1]
    columns[:-1] |= pixels[1:]
    neighbors = columns.copy()
    neighbors[:, 1:] |= columns[:, :-1]
    neighbors[:, :-1] |= columns[:, 1:]
    return neighbors


_LARGE_GRAY_SHARE = 0.05
"""The share of midtone pixels past which a frame's gray area is large: the frame is
cleared through black. A card's antialiased type stays under 2%, so a track change is
not."""

_PIN_TOOLS = ("pinctrl", "raspi-gpio")
"""The kernel's SPI driver owns the chip select, so the GPIO character device cannot
claim it. These tools write the pin registers behind the driver."""


_ROOM_TEMPERATURE_C = 25

_REFRESH_WITHOUT_SENSOR = 0xD7
"""The driver's 0xF7 without bit 5, which loads the temperature from the sensor."""


def _white_border(epd: Any) -> None:
    """Hold the margin at paper.

    Every driver init sets the border mode, and none leaves it white: bilevel
    follows the black-to-white row and flashes it, 4-gray follows
    black-to-black and drives it solid, partial holds VCOM and drifts. So this
    follows every init but the one a clear through black runs on.
    """
    epd.send_command(0x3C)
    epd.send_data(_BORDER_WHITE)


_BORDER_WHITE = 0x60
"""Border Waveform Control (0x3C): A[7:6]=01 holds the margin at a fixed level,
A[5:4]=10 makes that level VSL, the pole the waveform's white-holding row drives to."""


def _pack_mono(shades: Shades) -> bytes:
    import numpy as np

    return np.packbits(shades >= _PAPER_SHADE, axis=1).tobytes()


def _all_white(shades: Shades) -> bool:
    return bool((shades == len(GRAY_SHADES) - 1).all())


def shades_of(image: Image) -> Shades:
    import numpy as np

    return np.asarray(image.convert("L"), dtype=np.uint8) >> _SHADE_BITS


def _pack_gray(shades: Shades) -> tuple[bytes, bytes]:
    import numpy as np

    new = np.array(_GRAY_NEW, dtype=np.uint8)[shades]
    old = np.array(_GRAY_OLD, dtype=np.uint8)[shades]
    return np.packbits(new, axis=1).tobytes(), np.packbits(old, axis=1).tobytes()


# The 4-gray bank bits per shade, darkest first, as the driver's display_4Gray
# writes them. Only the panel's own lookup table orders the middle two, and the
# self-test's --gray ramp checks them.
_GRAY_NEW = (1, 0, 1, 0)
_GRAY_OLD = (1, 1, 0, 0)


def _holding_lut(epd: Any) -> list[int] | None:
    """The partial waveform with its two no-change rows zeroed.

    Stock, those rows still apply drive (0x15 and 0x08), which is invisible on
    a pure black-and-white panel and takes a held midtone the rest of the way
    to its pole on the first tick. Zeroed, a held pixel keeps its charge.
    """
    stock = getattr(epd, "Lut_Partial", None)
    if stock is None:
        return None
    lut = list(stock)
    for row in _LUT_HELD_ROWS:
        lut[row * _LUT_ROW : (row + 1) * _LUT_ROW] = [0x00] * _LUT_ROW
    return lut


_LUT_HELD_ROWS = (0, 3)

_LUT_ROW = 10
"""The partial waveform is five ten-byte rows, one per old/new bit transition then VCOM.
Rows 0 and 3 are black holding black and white holding white."""

_DEEP_CLEAN_CYCLES = 8
"""Enough passes to lift retained ghosting."""

_CS_ALT = "a0"
"""SPI0_CE0 is alt function 0 on every Pi model."""


def rotated_size(width: int, height: int, degrees: int) -> tuple[int, int]:
    return (height, width) if degrees in (90, 270) else (width, height)


class RotatedPanel(Panel):
    def __init__(self, panel: Panel, degrees: int):
        self._panel = panel
        self._degrees = degrees
        self.width, self.height = rotated_size(panel.width, panel.height, degrees)

    def paint_full(self, image: Image, *, grows: bool = False) -> None:
        # At a quarter turn paint_partial paints in full, so no partial follows.
        grows = grows and self._degrees in (0, 180)
        self._panel.paint_full(self._turned(image), grows=grows)

    def paint_partial(self, image: Image, strip: Strip) -> bool:
        turned_image = self._turned(image)
        if self._degrees == 0:
            return self._panel.paint_partial(turned_image, strip)
        if self._degrees == 180:
            return self._panel.paint_partial(
                turned_image, Strip(self.height - strip.bottom, self.height - strip.top)
            )
        # A quarter turn puts the strip down one side, and a strip is rows.
        self._panel.paint_full(turned_image)
        return False

    def _turned(self, image: Image) -> Image:
        return image.rotate(self._degrees, expand=True) if self._degrees else image

    def sleep(self) -> None:
        self._panel.sleep()

    def deep_clean(self) -> None:
        self._panel.deep_clean()
