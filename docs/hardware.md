# Hardware

Three pieces: a Raspberry Pi, a USB audio interface between it and the
turntable, and, optionally, a Waveshare e-ink panel on the Pi's GPIO header.
[setup.md](setup.md) is the install order. This is what the parts have to be
and why.

## Raspberry Pi

Any Pi that runs Raspberry Pi OS Lite (64-bit) and has a USB port for the
interface. The work is one analysis loop measuring 100 ms audio frames, which
asks little of any Pi. The e-ink panel is what needs the 40-pin GPIO header.

## Audio interface

Any USB audio interface with a line-level RCA/analog input.

Most interfaces have no phono preamp / RIAA EQ, so **your turntable must output
line level**, via a built-in or inline preamp. A bare phono signal is too quiet
and bass-light. It also breaks the level thresholds: the `[state]` cutoffs in
`config.toml` are calibrated in dBFS against a line-level signal, so a phono
signal sits below `silence_threshold_dbfs` for most of a side and the deck
reads as idle while it plays.

Wiring: turntable RCA → (phono preamp, if needed) → interface line in → USB → Pi.

Levels are measured over the music band (300 Hz – 5 kHz) rather than broadband,
so turntable rumble and warp, which sit below that band and are often louder
than the music, can't hold the level up through a gap. Everything in
[state-machine.md](state-machine.md) is in that domain.

## e-ink panel

Optional. A Waveshare e-ink panel shows the current track: title, album,
artist, side/track, next track, and a progress bar.

The default is the 13.3" mono HAT (`driver = "epd13in3k"`), but any panel with
a `waveshare_epd` driver module works. `driver` must name that module for your
exact panel, and `rotate` (0/90/180/270) matches how you mounted it. A wrong or
missing driver logs a warning and disables the display rather than crashing, so
it's safe to iterate. Record Keeper also runs with no panel attached.

The panel's driver library isn't on PyPI; `scripts/pi-setup.sh` installs it
from Waveshare's e-Paper repo along with the SPI/GPIO deps, unless you pass
`--no-eink`.

### Panel care

Following the [Waveshare 13.3inch e-Paper HAT (K)
manual](https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual), Record
Keeper protects the panel automatically, with nothing to configure:

- **Sleeps when idle.** A panel held powered sits in a high-voltage state the
  manual warns "will damage the e-Paper and cannot be repaired." So once a
  screen has been static for ~3 minutes (long enough to outlast track gaps and
  side flips) it deep-sleeps, and the shown image stays visible. Idle is the
  usual state, so the panel is usually asleep.
- **Re-draws twice a day.** A sleeping static screen is refreshed every 12 h so
  it can't burn in (the manual asks for a refresh at least every 24 h).
- **Blanks on shutdown.** On `Ctrl+C` / `systemctl stop` it cycles the panel
  fully clean (a few black/white passes) and sleeps, so no ghost is left for
  storage. Shutdown then takes ~15–30 s. That is expected, not a hang.
- **Parks the SPI chip select.** Sleeping cuts the panel's supply, but the Pi's
  SPI driver leaves its chip select (GPIO 8) driven at 3.3 V. That back-feeds
  the powered-down controller through the pin's protection diode, and the
  screen drifts to a mottled gray over a few minutes. Record Keeper drives the
  pin low whenever the panel sleeps, using `pinctrl` (or `raspi-gpio` on older
  Pi OS). Both ship with Raspberry Pi OS. Without them the display still works.
  It grays while idle, and the next refresh undoes that.

**Progress-bar rate (`progress_refresh_s`).** The bar advances by flash-free
partial refreshes, which the manual exempts from its 180 s interval, but every
refresh counts toward the panel's ~1,000,000-refresh rated life. At 30 s that's
decades of normal listening, and 10 s still buys a few years of heavy use.
Avoid values like 3 s on an always-on build. Heavy use could reach the rated
life within a year or two, and the panel needs a clean-up full-refresh flash
every ~1 minute. 15–30 s is the best balance.

The setting is a floor, not a fixed rate. A long track's ticks are spaced out
so they fit the run of partial refreshes allowed between clean-up flashes.
Otherwise a side-long piece flashes partway through with nothing on screen
having changed. Tracks short enough to fit tick at the configured rate.

A ghosted panel (faint retained image) is almost always recoverable retention,
not permanent burn-in. Deep-clean it:

```bash
uv run python -m record_keeper.notify.eink --clear
```

Keep the panel indoors at room temperature. Its rated operating range is
**0–40 °C**, and below freezing it won't refresh cleanly; Waveshare says to let
a cold panel sit at ~25 °C for 6 hours first. Direct sunlight and UV permanently
damage the film, and that is the one thing here no refresh undoes.
