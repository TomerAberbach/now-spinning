# Setup: from blank SD card to running service

Have the parts to hand before you start: [hardware.md](hardware.md) covers what
to buy and how to wire it. Now Spinning installs from PyPI, so the Pi needs no
checkout. One script does the work of every step marked **[script]**.

## 1. Flash the SD card (on your computer)

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
(`brew install --cask raspberry-pi-imager` on macOS):

1. **OS:** Raspberry Pi OS Lite (64-bit), since nothing here needs a desktop. In
   the Imager it sits under **Raspberry Pi OS (other)** → **Raspberry Pi OS Lite
   (64-bit)**.
2. **Storage:** your SD card.
3. When prompted to apply OS customisation, say yes and set:
   - hostname: `now-spinning`
   - username `pi` + a password
   - your Wi-Fi credentials (skip if using Ethernet)
   - **enable SSH** (Services tab)
   - the time zone the turntable is in. A fact that says "after noon" means the
     listener's noon, and it reads the clock the Pi is set to. Change it later
     with `sudo timedatectl set-timezone America/New_York`.
4. Write, eject, and insert the card into the Pi.

## 2. Boot and connect

Plug in the USB audio interface, power the Pi, wait a minute, then:

```bash
ssh pi@now-spinning.local
```

## 3. Install Now Spinning **[script]**

On the Pi:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi-setup | bash
```

This installs `libportaudio2` and `uv`, installs Now Spinning as a `uv` tool,
writes a config directory at `~/now-spinning`, ensures your user is in the
`audio` group, and sets up the e-ink panel (see below). Pass `--no-eink` to skip
the panel, or a path to put the config directory somewhere else:

```bash
curl -LsSf .../scripts/pi-setup | bash -s -- --no-eink /srv/now-spinning
```

The config directory is the whole of the install. Every path in `config.toml` is
resolved against it, so the caches and the journals are written beside the
config wherever the service is started from.

**Then exit and re-enter SSH.** The `uv` installer puts `~/.local/bin` on your
`PATH` via `~/.profile`, and that takes effect only on a new login shell. Until
then, `now-spinning` fails with `bash: now-spinning: command not found`:

```bash
exit
ssh pi@now-spinning.local
```

## 4. Configure

### ACRCloud project

At [console.acrcloud.com](https://console.acrcloud.com), create an
**Identification** project (Audio & Video Recognition) with:

| Setting                  | Value                                                                                              |
| ------------------------ | -------------------------------------------------------------------------------------------------- |
| Audio Source             | **Recorded Audio**, since vinyl has surface noise; "Line-in" means clean digital streams and files |
| Audio Engine             | **Audio Fingerprinting**                                                                           |
| Buckets                  | **ACRCloud Music**                                                                                 |
| 3rd Party ID Integration | none: leave every box unchecked, since the payload contains ACR and Discogs metadata only          |
| Include Works            | unchecked                                                                                          |

The new project's page lists the **Host**, **Access Key**, and **Secret Key**
that go into `.env` below.

### On the Pi

Edit the files the setup script wrote into `~/now-spinning`:

- **`.env`** (secrets): `ACR_ACCESS_KEY`, `ACR_ACCESS_SECRET`, `ACR_HOST` (from
  the ACRCloud project above, e.g. `identify-us-west-2.acrcloud.com`) and
  `DISCOGS_TOKEN` (from `discogs.com/settings/developers`). They are read from
  this file alone, the one beside `config.toml`.

- **`config.toml`** (non-secrets): at minimum `[audio] device`, and
  `[webhook] url` once you have a receiver. Until then set
  `[webhook] enabled = false`, because the transitions are journaled either way.
  Find your interface's device name with:

  ```bash
  ~/.local/share/uv/tools/now-spinning/bin/python -m sounddevice
  ```

  `uv tool install` puts the `now-spinning` command on your `PATH` and holds its
  dependencies in an environment of its own, so anything reached as a module is
  run through the interpreter in that environment.

## 5. Test in the foreground

Every command below reads `config.toml` from the directory it runs in, so run
them from the config directory:

```bash
cd ~/now-spinning
```

With the turntable playing:

```bash
now-spinning -v
```

Watch for state transitions and a successful identification. With `-v`, a
`level=… floor=…` line prints every second. When transitions fire at the wrong
time, compare those numbers against the `[turntable]` bounds in `config.toml`.
The interface must receive line-level audio: a bare phono signal is too quiet
and breaks the level bounds (see [hardware.md](hardware.md)).

### Debugging misbehaving state detection

Record an album session to a WAV while running live:

```bash
now-spinning -v --wav session.wav
```

Then copy it to your computer
(`scp pi@now-spinning.local:now-spinning/session.wav .`) and replay the same
session through the full pipeline without the hardware:

```bash
now-spinning -v --replay session.wav
```

## 6. Install as a service

`service-unit` prints a systemd unit naming the user, the executable and the
config directory of the install it is run from. The config path in it is
absolute, so the service starts from anywhere. It runs from the install
directory even so, because `lgpio` creates its notification FIFO under a
relative name, and a service started in `/` cannot write there. Without it every
`gpiozero` pin factory fails in turn and the panel comes up disabled. From the
config directory:

```bash
now-spinning service-unit | sudo tee /etc/systemd/system/now-spinning.service
sudo systemctl daemon-reload
sudo systemctl enable --now now-spinning
```

Run all three again to update the unit after an upgrade or a move.
`daemon-reload` is what makes systemd read the rewritten file rather than the
one it already loaded.

Follow logs with:

```bash
journalctl -u now-spinning -f
```

## e-ink now-playing panel

`pi-setup` sets up a Waveshare e-ink panel by default: it enables SPI, installs
the C toolchain `lgpio` compiles against, and installs the `eink` extra, which
contains Pillow, the GPIO/SPI packages and the panel drivers. The starting
config ships `[eink] enabled = true`, so the `config.toml` it writes has the
panel on. Pass `--no-eink` to skip all of that and leave the panel off. To add
the panel to an install made without it, install the extra:

```bash
echo "RPi.GPIO; sys_platform == 'never'" >/tmp/overrides.txt
uv tool install --overrides /tmp/overrides.txt "now-spinning[eink]"
```

The override drops `RPi.GPIO`, which `waveshare-epaper` declares and its
Raspberry Pi path never imports: it drives the panel through `gpiozero` and
`spidev`, installed beside it. `RPi.GPIO` publishes wheels for armv6l alone, so
64-bit Raspberry Pi OS compiles it from source to install a library nothing
loads, and the library fails on a Pi 5.

The drivers come from
[`waveshare-epaper`](https://pypi.org/project/waveshare-epaper/), a
redistribution of Waveshare's own, pinned to the release whose files match the
commit the panel driver was written against. Waveshare publishes them to no
index. A release can't name their repo, because PyPI rejects a package whose
dependencies point at a URL. `[eink] driver` names one of those modules and is
imported at runtime, so a panel whose driver is missing leaves the panel off and
the rest of the app running.

All that's left is matching the panel in `config.toml`:

```toml
[eink]
enabled = true
driver = "epd13in3k"   # Waveshare's driver module for your exact panel
rotate = 0             # 0/90/180/270 to match how the panel is mounted
```

See [hardware.md](hardware.md#e-ink-panel) for picking `driver` and `rotate`,
and for how Now Spinning protects the panel while it runs. Reboot to apply SPI,
then restart the service and watch `journalctl -u now-spinning -f` for the panel
to come up, or for the warning that explains why it didn't.

To check the panel directly, draw a test frame:

```bash
panel=~/.local/share/uv/tools/now-spinning/bin/python
$panel -m now_spinning.notify.eink                      # uses config.toml's driver
$panel -m now_spinning.notify.eink --driver epd13in3k   # try another panel
```

It prints the panel size and paints the frame, or explains why the panel failed
to open.

## Debugging a past album session

Every process writes journals: one JSONL entry per thing that happened, on the
audio's own time base, including every identifier request and response and every
decision the playhead made. The journal ignores the log level, so a session that
misbehaved can be diagnosed after the fact. Pull the newest one off the Pi:

```bash
scp "pi@now-spinning.local:now-spinning/journals/$(
  ssh pi@now-spinning.local ls -t now-spinning/journals | head -1)" .
```

See [journal.md](journal.md) for the entry kinds.
`jq -r 'select(.kind != "levels")'` gives a readable session summary.

`pi-setup` enables persistent journald storage, so the terminal logs remain
after a reboot as well. If you set your Pi up before that existed, re-run it
once. Those logs render the same entries:

```bash
ssh pi@now-spinning.local journalctl -u now-spinning --since "-2h" > session.log
```

`--since`/`--until` take `"-2h"`-style offsets or `"2026-07-10 13:00"`
timestamps, and `-b` limits to the current boot.

The journal reconstructs everything but the audio. To answer a question about
the level measurement itself, or about what the identifier was given, record the
next session with `--wav` as in step 5. That WAV replays offline through
`--replay`, and can become a regression example (see `examples/readme.md`).

## Updating later

On the Pi:

```bash
uv tool upgrade now-spinning
sudo systemctl restart now-spinning
```

An upgrade leaves your config directory untouched, since the package holds no
part of it.

To run a change you have not released, install from your checkout instead of
from PyPI. `scripts/sync-to-pi` rsyncs the repo to `~/now-spinning-src`, and
`uv tool install --force --editable ~/now-spinning-src` points the same command
at it.
