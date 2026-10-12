# Hardware

Now Spinning runs on a Raspberry Pi. A
[USB audio interface](https://en.wikipedia.org/wiki/Audio_interface) connects
the turntable to the Pi, and a Waveshare
[e-ink](https://en.wikipedia.org/wiki/Electronic_paper) panel on the Pi's
[GPIO](https://en.wikipedia.org/wiki/General-purpose_input/output) header shows
what is playing. The panel is optional. Installing it all is in
[setup](setup.md), how a level is measured in
[the audio signal](audio-signal.md), and what the panel shows in
[the e-ink panel](eink.md).

## The signal path

```
turntable RCA → phono preamp (if the turntable has none) → interface line in → USB → Pi
```

## Raspberry Pi

Any Pi that runs Raspberry Pi OS Lite (64-bit) and has a USB port for the
interface. The analysis measures one block of audio every 100 ms, so every Pi
model is fast enough. The e-ink panel needs the 40-pin GPIO header.

## Audio interface

Any USB audio interface with a
[line-level](https://en.wikipedia.org/wiki/Line_level) analog input, on
[RCA](https://en.wikipedia.org/wiki/RCA_connector) or a jack. Set
`[audio] device` to a substring of the interface's name. The setup document has
the command that lists the names.

The turntable must output line level. Most interfaces lack a
[phono preamp](https://en.wikipedia.org/wiki/Phono_stage), so a turntable
without a built-in preamp needs one inline. A bare phono signal is too quiet and
lacks the [RIAA equalization](https://en.wikipedia.org/wiki/RIAA_equalization)
that restores its bass. The `[turntable]` level bounds in `config.toml` are
calibrated in [dBFS](https://en.wikipedia.org/wiki/DBFS) against a line-level
signal, so fed phono, the level is below the quiet bound (the level at or below
which a block of audio counts as quiet) for most of a side, and the turntable
reads as idle while a record plays.

## E-ink panel

A Waveshare e-ink panel shows what is playing: the track's title, the record,
the artist, the side and track number, the next track and a progress bar.

The default is the 13.3" mono
[HAT](<https://en.wikipedia.org/wiki/Raspberry_Pi#Add-on_boards_(HATs)>) (K),
and any panel whose Waveshare driver module offers the same partial and
four-gray refreshes works.

The panel needs [SPI](https://en.wikipedia.org/wiki/Serial_Peripheral_Interface)
enabled on the Pi, and the setup script enables it. A panel that is unwired, or
a driver that is missing, leaves the panel off and the rest of the process
running. With `[eink] enabled` off, Now Spinning runs with no panel.

### Panel care

Waveshare's manual for the
[13.3inch e-Paper HAT (K)](<https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual>)
sets the rules the panel is driven under. Now Spinning follows them without
configuration:

- **Sleep** the panel between refreshes
- **Refresh** an unchanged frame at least daily
- **Blank** the panel before power is cut

Keeping a sleeping panel from graying needs `pinctrl` or, on older Raspberry Pi
OS, `raspi-gpio`, to drive the chip select pin low. Both ship with the OS.

## Appendix: in the code

- `now_spinning/audio/device.py`: the sound device source, and the stall
  detection that exits the process when blocks stop arriving
- `now_spinning/audio/levels.py`: the in-band level measurement
- `now_spinning/notify/eink/panel.py`: the panel, its sleep rule, the chip
  select parking, and the waveform and register reasons in its comments
- `now_spinning/notify/eink/schedule.py`: the sleep grace and the anti-burn-in
  interval
- `now_spinning/notify/eink/selftest.py`: `python -m now_spinning.notify.eink`
- `now_spinning/templates/now-spinning.service`: the unit's ordering after the
  time sync
- `scripts/pi-setup`: the `audio` group, SPI, and the `eink` extra
- `pyproject.toml`: the `eink` extra and the pinned driver redistribution, since
  Waveshare publishes the drivers to no index
- Config: `[audio]`, `[turntable]`, `[eink]`
