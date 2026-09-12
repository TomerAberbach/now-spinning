"""The panel itself: a rendered frame's destination.

Per Waveshare's manual [1], the panel sleeps whenever it isn't actively
updating (a static screen held powered sits in a damaging high-voltage state).
The retained image stays visible while the panel sleeps, and the SPI chip
select is parked low so nothing back-feeds the powered-down panel.

[1] https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual
"""

from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ... import journal
from ...config import EinkConfig
from ...journal import entries

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray
    from PIL.Image import Image

    # The image as one level index per pixel, row-major.
    Levels = NDArray[np.integer[Any]]

# The gray levels the panel can show, darkest first. A frame is quantized to
# them, evenly spaced over the byte, so a level's byte is its index times 85
# and ``byte >> 6`` is a byte's level index.
GRAY_LEVELS = (0, 85, 170, 255)
_LEVEL_BITS = 6
# The darker half of the levels is ink wherever a frame is flattened to one
# bit, and the lighter half paper.
_PAPER_LEVEL = len(GRAY_LEVELS) // 2
# The same cutoff on a byte: at or above it flattens to 255, below it to 0.
# Paper and ink for a gray, opaque and transparent for an alpha.
MID_GRAY = _PAPER_LEVEL << _LEVEL_BITS

# Black/white flushes done on shutdown. One pass leaves a ghost that deepens as
# the unpowered panel's particles keep settling; several fully reset them.
_CLEAR_CYCLES = 3

# Tools that can set a pin's function and level directly, newest first. The
# chip select is owned by the kernel's SPI driver, so it can't be claimed
# through the GPIO character device; these write the pin registers directly,
# bypassing the driver.
_PIN_TOOLS = ("pinctrl", "raspi-gpio")

# The chip select's alt function: SPI0_CE0 is alt 0 on every Pi that runs this,
# alongside MISO/MOSI/SCLK. Parking drives the pin as an ordinary output, which
# takes it away from the SPI controller until it is handed back.
_CS_ALT = "a0"

# The panel holds two one-bit RAM banks. Under the bilevel waveform the "new"
# bank alone is the image and a set bit is paper; under the 4-gray waveform the
# pair is a two-bit level and the polarity is the other way up. These are the
# 4-gray bank bits per level, darkest first, read out of the driver's own
# display_4Gray and confirmed against the panel with ``--gray``: the middle
# two are the pair whose order only the panel's lookup table knows. Black and
# white are on matching bits, which is what keeps a bilevel strip preserved
# in a 4-gray frame.
_GRAY_NEW = (1, 0, 1, 0)
_GRAY_OLD = (1, 1, 0, 0)

# Border Waveform Control (0x3C), which drives the inactive margin around the
# image. A[7:6] chooses how: 00 follows one of the waveform's rows, 01 holds a
# fixed level, 10 VCOM, 11 high-Z; A[5:4] picks that fixed level: 00 VSS,
# 01 VSH1, 10 VSL, 11 VSH2. Paper is the pole VSL drives to — the waveform's
# white-holding row is VSL where its black-holding row is VSH1 — so holding the
# margin there sinks it into the page.
_BORDER_WHITE = 0x60

# The partial waveform is five ten-byte rows — one per transition between the
# banks' old and new bit, then VCOM. These two are the rows for a pixel whose
# bit did not change: black holding black, and white holding white.
_LUT_ROW = 10
_LUT_HELD_ROWS = (0, 3)


def _set_pin(pin: int, *options: str) -> bool:
    """Set a pin's function and level ("op", "dl"; "a0"). False if no tool worked."""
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


def levels_of(image: Image) -> Levels:
    """The image as a row-major array of level indices."""
    import numpy as np

    return np.asarray(image.convert("L"), dtype=np.uint8) >> _LEVEL_BITS


def _pack_mono(levels: Levels) -> bytes:
    """Pack level indices into the bilevel waveform's bank: a set bit is paper."""
    import numpy as np

    return np.packbits(levels >= _PAPER_LEVEL, axis=1).tobytes()


def _pack_gray(levels: Levels) -> tuple[bytes, bytes]:
    """Pack level indices into the 4-gray waveform's pair of banks."""
    import numpy as np

    new = np.array(_GRAY_NEW, dtype=np.uint8)[levels]
    old = np.array(_GRAY_OLD, dtype=np.uint8)[levels]
    return np.packbits(new, axis=1).tobytes(), np.packbits(old, axis=1).tobytes()


def _white_border(epd: Any) -> None:
    """Hold the margin at paper.

    Every init sets its own border behaviour and none of them settle on white:
    the bilevel one follows the black-to-white row, which flashes the margin on
    each full frame; the 4-gray one follows black-to-black, which drives it
    solid; the partial one holds VCOM, which drifts. So this follows each of
    them, except in the closing flush, where the flash is what takes the margin
    back to paper (see :meth:`WaveshareDisplay._flush`).
    """
    epd.send_command(0x3C)
    epd.send_data(_BORDER_WHITE)


def _holding_lut(epd: Any) -> list[int] | None:
    """The partial waveform with its two no-change transitions zeroed.

    Stock, "black holds black" applies a real drive (0x15) and "white holds
    white" a lighter one, which is invisible on a panel that is already pure
    black and white and ruinous on one that isn't: a gray pixel's two banks
    agree, so it counts as unchanged, and the drive it is given for holding
    still takes it the rest of the way to the pole it was nearest. That is a
    frame's antialiasing gone on the first tick of the bar. Undriven, a pixel
    simply keeps its charge, which is what holding ought to mean; the bar's own
    white-to-black growth is a different row and is left alone.
    """
    stock = getattr(epd, "Lut_Partial", None)
    if stock is None:
        return None
    lut = list(stock)
    for row in _LUT_HELD_ROWS:
        lut[row * _LUT_ROW : (row + 1) * _LUT_ROW] = [0x00] * _LUT_ROW
    return lut


@dataclass(frozen=True)
class Strip:
    """Rows a partial refresh may redraw, and the promises that come with them.

    Not any rectangle. A strip spans the full width, because the RAM window a
    partial write addresses is written a row's stride at a time. It contains
    nothing but black and white, because a partial write goes into one RAM
    bank and the bilevel waveform reads a midtone there as a change to drive
    out. And what it holds only ever grows darker, which is the one transition
    that waveform resolves cleanly.

    Those are panel physics, and the contract is stated here rather than
    re-derived at the five places that draw, flatten, compare and address the
    thing.
    """

    top: int
    bottom: int

    def crop(self, width: int) -> tuple[int, int, int, int]:
        """The strip as a box, for the imaging library's benefit."""
        return (0, self.top, width, self.bottom)


class Display(ABC):
    """A rendered-frame destination sized in pixels."""

    width: int
    height: int

    @abstractmethod
    def render_full(self, image: Image) -> None: ...

    @abstractmethod
    def render_partial(self, image: Image, strip: Strip) -> bool:
        """Refresh the strip alone, and answer whether that is what happened.

        A panel that cannot refresh in part right now draws the frame in
        full instead, and says so. The caller journals the refresh the panel
        made rather than the one it asked for, and a flash nobody can
        account for is what an account of the request alone leaves behind.
        """
        ...

    @abstractmethod
    def sleep(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...


class RotatedDisplay(Display):
    """A panel turned to face the room, presented in its logical orientation.

    A panel is wired in whatever orientation the frame it is mounted in demands,
    and everything above this — the renderer, the sink, the self-test — should
    only ever have to think in the orientation someone reads it in. So the
    turn happens once, here, rather than at each of them.

    A quarter turn has no partial refresh: it puts the strip down one side,
    and a strip is rows. Such a frame is drawn in full.
    """

    def __init__(self, panel: Display, degrees: int):
        self._panel = panel
        self._degrees = degrees
        swapped = degrees in (90, 270)
        self.width = panel.height if swapped else panel.width
        self.height = panel.width if swapped else panel.height

    def render_full(self, image: Image) -> None:
        self._panel.render_full(self._turned(image))

    def render_partial(self, image: Image, strip: Strip) -> bool:
        turned = self._turned(image)
        if self._degrees == 0:
            return self._panel.render_partial(turned, strip)
        if self._degrees == 180:
            return self._panel.render_partial(
                turned, Strip(self.height - strip.bottom, self.height - strip.top)
            )
        self._panel.render_full(turned)
        return False

    def sleep(self) -> None:
        self._panel.sleep()

    def close(self) -> None:
        self._panel.close()

    def _turned(self, image: Image) -> Image:
        return image.rotate(self._degrees, expand=True) if self._degrees else image


def open_panel(config: EinkConfig) -> Display | None:
    """The configured panel, in the orientation someone reads it in; None
    where it cannot be opened."""
    panel = WaveshareDisplay.open(config.driver)
    return None if panel is None else RotatedDisplay(panel, config.rotate)


class WaveshareDisplay(Display):
    """A Waveshare e-paper panel driven through its own driver module.

    The drivers are Waveshare's, installed through ``waveshare-epaper``, a
    redistribution of them that an index can serve (see the ``eink`` extra).
    ``epaper.epaper`` imports one by the panel's name.

    ``set_pin`` sets a pin's function and level, for parking the chip select
    and handing it back; it answers False where no tool could.
    """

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
        self._partial_armed = False
        self._slept = False  # a fresh panel is clean (open() clears it)
        self._bus_open = True
        cs_pin = getattr(epd, "cs_pin", None)
        self._cs_pin: int | None = cs_pin if isinstance(cs_pin, int) else None
        self._cs_parked = False

    @classmethod
    def open(cls, driver: str) -> WaveshareDisplay | None:
        """Import the driver, wake the panel, and clear it; None on failure."""
        try:
            # typings/epaper.pyi describes a package installed on the Pi alone,
            # so the machine checking the types has the stub and never the
            # source.
            import epaper  # pyright: ignore[reportMissingModuleSource]

            module = epaper.epaper(driver)
            epd = module.EPD()
            epd.init()
            _white_border(epd)
            epd.Clear()
        except Exception:
            journal.write(entries.EinkUnavailable(driver=driver))
            return None
        return cls(epd, module.epdconfig)

    def _park_cs(self) -> None:
        """Hold the chip select low while the panel's supply is off.

        Sleeping cuts the panel's power, but the SPI driver leaves its chip
        select driven high. 3.3V into an unpowered controller flows through the
        pin's protection diode into its supply rail, half-powering it: the
        screen drifts to a mottled gray over the following minutes. Parking the
        line at 0V leaves every signal into the panel at 0V, as intended.
        """
        if self._cs_pin is None or self._cs_parked:
            return
        if self._set_pin(self._cs_pin, "op", "dl"):
            self._cs_parked = True
        else:
            self._cs_pin = None  # no tool available; stop trying
            journal.write(entries.EinkCsUnparkable())

    def _wake_bus(self) -> None:
        """Reopen the SPI device and hand the chip select back to it.

        Sleeping the panel ends in the driver's ``module_exit``, which closes
        the SPI device and cuts the module's power pin, and no later ``init()``
        opens either again: without this, the first command after a sleep
        fails on a closed descriptor, and the panel stays frozen for the rest
        of the process. Parking left the chip select an ordinary output, which the
        SPI controller cannot assert through, so it goes back to its alt
        function rather than merely to an idle level.
        """
        if not self._bus_open:
            self._epdconfig.module_init()
            self._bus_open = True
        if self._cs_parked and self._cs_pin is not None:
            self._set_pin(self._cs_pin, _CS_ALT)
            self._cs_parked = False

    def _levels(self, image: Image) -> Levels:
        """The frame as level indices, which must be in the panel's own
        orientation: a rotation is turned before it reaches this."""
        if image.size != (self.width, self.height):
            raise ValueError(
                f"frame is {image.size[0]}x{image.size[1]}, "
                f"panel is {self.width}x{self.height}"
            )
        return levels_of(image)

    def _arm_partials(self) -> None:
        """Enter partial-refresh mode, with the margin held at paper."""
        self._epd.init_Part()
        _white_border(self._epd)

    def render_full(self, image: Image) -> None:
        levels = self._levels(image)
        self._wake_bus()
        self._epd.init()
        _white_border(self._epd)
        if self._slept:
            # The manual notes the first refresh after deep sleep can be
            # unclean; clear once on wake.
            self._epd.Clear()
            self._slept = False
        # Only a frame containing a midtone is worth the 4-gray waveform; a
        # blank or bilevel one keeps the faster, calmer bilevel path.
        if bool((levels % 3).any()):
            self._render_gray(levels)
        else:
            # display_Base flashes once and registers this frame as the base for
            # subsequent partials; init_Part then arms partial-refresh mode.
            self._epd.display_Base(_pack_mono(levels))
            self._arm_partials()
        self._partial_armed = True

    def _render_gray(self, levels: Levels) -> None:
        """Draw a frame through the 4-gray waveform, then re-arm partials.

        A partial update refreshes the whole panel, not the addressed rows: the
        RAM window says where the written bytes go, nothing more. What spares
        the rest of the screen is that both banks already agree there, so every
        pixel outside the bar is held at the value it is already showing.

        A gray frame breaks that twice over. The two waveforms disagree about
        which bit is ink, so it leaves paper at (0, 0), which the bilevel
        waveform reads as black holding black and drives dark, and ink at
        (1, 1), which it lightens: the picture turns into its own negative as
        the bar ticks. So the banks are rewritten with the frame flattened to
        one bit, in the polarity the bilevel waveform expects, RAM only and
        with no update — the panel goes on showing its grays while its banks
        agree with what a partial will assume it finds.

        That leaves every gray counting as a pixel that did not change, which
        is only worth anything if not changing means not being driven; stock,
        it doesn't (see :func:`_holding_lut`), and the frame flattens to match
        its own banks on the first tick. So the held rows of the partial
        waveform are zeroed too, and the two together are what keep the grays.
        """
        new, old = _pack_gray(levels)
        self._epd.init_4GRAY()
        _white_border(self._epd)
        self._epd.send_command(0x24)
        self._epd.send_data2(new)
        self._epd.send_command(0x26)
        self._epd.send_data2(old)
        self._epd.TurnOnDisplay_4GRAY()
        self._arm_partials()
        held = _holding_lut(self._epd)
        if held is not None:
            self._epd.Lut(held)  # after init_Part, which loads the stock one
        flattened = _pack_mono(levels)
        for command in (0x24, 0x26):
            self._address_strip(0, self.height)
            self._epd.send_command(command)
            self._epd.send_data2(flattened)

    def render_partial(self, image: Image, strip: Strip) -> bool:
        if not self._partial_armed:
            self.render_full(image)
            return False
        y0, y1 = strip.top, strip.bottom
        buffer = _pack_mono(self._levels(image))
        self._wake_bus()
        epd = self._epd
        stride = self.width // 8
        self._address_strip(y0, y1)
        epd.send_command(0x24)  # write the strip's rows to the new-image bank
        epd.send_data2(buffer[y0 * stride : y1 * stride])
        epd.TurnOnDisplay_Part()
        return True

    def _address_strip(self, y0: int, y1: int) -> None:
        """Point the panel's RAM window and cursor at the strip's rows.

        The driver's own display_Partial masks the RAM-address high byte with
        0x01, so any row >= 512 is misaddressed by -512 (the bar, near the
        bottom, is drawn at the top). Set the window ourselves with the full
        high byte, exactly as init() does, confined to the strip's rows. Only
        the progress bar is in the strip and it only grows (white->black), the
        clean direction for the partial waveform, so no ghost accumulates.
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

    def sleep(self) -> None:
        # The manual: a panel left powered between refreshes sits in a high
        # voltage state that damages it. Sleep loses the base image, so the
        # next refresh must be a full one (init re-arms partials).
        try:
            self._epd.sleep()
        except Exception as error:
            journal.write(entries.EinkPanelFailed.of(error, action="sleep"))
        # Marked closed even when the command failed: a sleep that raised
        # part-way is itself most likely a bus that has already gone, and
        # reopening it is what recovers.
        self._bus_open = False
        self._park_cs()
        self._partial_armed = False
        self._slept = True

    def _flush(self, cycles: int) -> None:
        # Cycle black<->white, ending white, to reset the particles. One pass
        # leaves a ghost that deepens as the unpowered panel settles; more
        # passes lift accumulated retention.
        #
        # The one path that leaves the init's own border behaviour alone. A
        # held margin (see _white_border) keeps its charge rather than being
        # driven, which is what a frame beside it requires everywhere else and
        # what leaves it dark here: these are the only black frames the panel
        # is given, and nothing afterwards drives the margin back to paper.
        # The bilevel init follows the black-to-white row, so the margin
        # flashes with each cycle and ends where the screen does.
        self._wake_bus()
        black = bytes(self.width // 8 * self.height)  # no bit set: no paper
        self._epd.init()
        for _ in range(cycles):
            self._epd.display(black)
            self._epd.Clear()
        self.sleep()

    def close(self) -> None:
        try:
            self._flush(_CLEAR_CYCLES)  # leave the panel blank for storage
        except Exception as error:
            journal.write(entries.EinkPanelFailed.of(error, action="clear"))
            # A flush that failed part-way left the panel powered, in the
            # manual's damaging high voltage state, with the chip select
            # feeding it. Losing the blank screen is the smaller price.
            self.sleep()

    def deep_clean(self, cycles: int = 8) -> None:
        """Aggressively clear retained ghosting with many black/white flushes."""
        self._flush(cycles)
