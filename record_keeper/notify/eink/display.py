"""The panel itself: a rendered frame's destination.

Per Waveshare's manual [1], the panel sleeps whenever it isn't actively
updating (a static screen held powered sits in a damaging high-voltage state).
The retained image stays visible while the panel sleeps, and the SPI chip
select is parked low so nothing back-feeds the powered-down panel.

[1] https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual
"""

from __future__ import annotations

import importlib
import logging
import subprocess
from typing import Protocol

log = logging.getLogger("record_keeper")

# Black/white flushes done on shutdown. One pass leaves a ghost that deepens as
# the unpowered panel's particles keep settling; several fully reset them.
_CLEAR_CYCLES = 3

# Tools that can set a pin's level directly, newest first. The chip select is
# owned by the kernel's SPI driver, so it can't be claimed through the GPIO
# character device; these write the pin registers behind its back.
_PIN_TOOLS = ("pinctrl", "raspi-gpio")


def _drive_pin(pin: int, level: str) -> bool:
    """Drive a GPIO pin high ("dh") or low ("dl"). False if no tool worked."""
    for tool in _PIN_TOOLS:
        try:
            subprocess.run(
                [tool, "set", str(pin), "op", level],
                check=True,
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        return True
    return False


class Display(Protocol):
    """A rendered-frame destination sized in pixels."""

    width: int
    height: int

    def render_full(self, image) -> None: ...

    def render_partial(self, image, box: tuple[int, int, int, int]) -> None: ...

    def clear(self) -> None: ...

    def sleep(self) -> None: ...

    def close(self) -> None: ...


class WaveshareDisplay:
    """A Waveshare e-paper panel driven through its ``waveshare_epd`` module."""

    def __init__(self, epd):
        self._epd = epd
        self.width: int = epd.width
        self.height: int = epd.height
        self._partial_armed = False
        self._slept = False  # a fresh panel is clean (open() clears it)
        cs_pin = getattr(epd, "cs_pin", None)
        self._cs_pin: int | None = cs_pin if isinstance(cs_pin, int) else None
        self._cs_parked = False

    @classmethod
    def open(cls, driver: str) -> WaveshareDisplay | None:
        """Import the driver, wake the panel, and clear it; None on failure."""
        try:
            module = importlib.import_module(f"waveshare_epd.{driver}")
            epd = module.EPD()
            epd.init()
            epd.Clear()
        except Exception:
            log.warning(
                "e-ink driver waveshare_epd.%s unavailable; display disabled",
                driver,
            )
            return None
        return cls(epd)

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
        if _drive_pin(self._cs_pin, "dl"):
            self._cs_parked = True
        else:
            self._cs_pin = None  # no tool available; stop trying
            log.debug("cannot park the e-ink chip select; panel may gray when idle")

    def _wake_bus(self) -> None:
        """Restore the chip select's idle level before talking to the panel."""
        if not self._cs_parked:
            return
        _drive_pin(self._cs_pin, "dh")
        self._cs_parked = False

    def render_full(self, image) -> None:
        # display_Base flashes once and registers this frame as the base for
        # subsequent partials; init_Part then arms partial-refresh mode.
        self._wake_bus()
        buffer = self._epd.getbuffer(image)
        self._epd.init()
        if self._slept:
            # The manual notes the first refresh after deep sleep can be
            # unclean; clear once on wake.
            self._epd.Clear()
            self._slept = False
        self._epd.display_Base(buffer)
        self._epd.init_Part()
        self._partial_armed = True

    def render_partial(self, image, box: tuple[int, int, int, int]) -> None:
        if not self._partial_armed:
            self.render_full(image)
            return
        _, y0, _, y1 = box  # the band spans the full width; only rows vary
        self._wake_bus()
        epd = self._epd
        buffer = epd.getbuffer(image)
        stride = self.width // 8
        self._address_band(y0, y1)
        epd.send_command(0x24)  # write the band's rows to the new-image bank
        epd.send_data2(buffer[y0 * stride : y1 * stride])
        epd.TurnOnDisplay_Part()

    def _address_band(self, y0: int, y1: int) -> None:
        """Point the panel's RAM window and cursor at the band's rows.

        The driver's own display_Partial masks the RAM-address high byte with
        0x01, so any row >= 512 is misaddressed by -512 (the bar, near the
        bottom, lands at the top). Set the window ourselves with the full high
        byte, exactly as init() does, confined to the band's rows. Only the
        progress bar lives in the band and it only grows (white->black), the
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

    def clear(self) -> None:
        self._wake_bus()
        self._epd.init()
        self._epd.Clear()
        self._partial_armed = False

    def sleep(self) -> None:
        # The manual: a panel left powered between refreshes sits in a high
        # voltage state that damages it. Sleep loses the base image, so the
        # next refresh must be a full one (init re-arms partials).
        try:
            self._epd.sleep()
        except Exception:
            log.exception("e-ink panel failed to sleep")
        self._park_cs()
        self._partial_armed = False
        self._slept = True

    def _flush(self, cycles: int) -> None:
        # Cycle black<->white, ending white, to reset the particles. One pass
        # leaves a ghost that deepens as the unpowered panel settles; more
        # passes lift accumulated retention.
        from PIL import Image

        self._wake_bus()
        black = self._epd.getbuffer(Image.new("1", (self.width, self.height), 0))
        self._epd.init()
        for _ in range(cycles):
            self._epd.display(black)
            self._epd.Clear()
        self._epd.sleep()
        self._park_cs()
        self._partial_armed = False
        self._slept = True

    def close(self) -> None:
        try:
            self._flush(_CLEAR_CYCLES)  # leave the panel blank for storage
        except Exception:
            log.exception("e-ink panel failed to clear/sleep")

    def deep_clean(self, cycles: int = 8) -> None:
        """Aggressively clear retained ghosting with many black/white flushes."""
        self._flush(cycles)
