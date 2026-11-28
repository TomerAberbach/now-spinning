# Setup

Have the parts from [hardware.md](hardware.md) to hand. Now Spinning installs
from PyPI, so the Pi needs no checkout. The config directory is described in
[running](running.md), the sentences a side ends with in [facts](facts.md), and
replaying a recording in [debugging](debugging.md).

## 1. Flash the SD card

On your computer, use
[Raspberry Pi Imager](https://www.raspberrypi.com/software/):

1. **OS:** Raspberry Pi OS Lite (64-bit), under **Raspberry Pi OS (other)**.
   Nothing here needs a desktop.
2. **Storage:** your SD card.
3. Apply OS customisation when asked:
   - hostname `now-spinning`
   - username `pi` and a password
   - your Wi-Fi credentials, unless the Pi is on Ethernet
   - SSH enabled, under Services
   - the time zone the turntable is in. A fact such as "after noon", the
     sentence shown when a side ends, is measured against the Pi's local clock.
     Change it later with `sudo timedatectl set-timezone America/New_York`.
4. Write the card, eject it, and put it in the Pi.

## 2. Boot and connect

Plug in the
[USB audio interface](https://en.wikipedia.org/wiki/Audio_interface), power the
Pi, wait a minute, then:

```bash
ssh pi@now-spinning.local
```

## 3. Install Now Spinning

On the Pi:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi-setup | bash
```

The script:

- installs the PortAudio and text-shaping runtimes and `uv`
- installs Now Spinning as a `uv` tool
- writes a config directory at `~/now-spinning`
- adds your user to the `audio` group
- enables persistent system logs

For the panel, it also:

- enables [SPI](https://en.wikipedia.org/wiki/Serial_Peripheral_Interface)
- installs the C toolchain the
  [GPIO](https://en.wikipedia.org/wiki/General-purpose_input/output) library
  compiles against
- installs the `eink` extra

Pass `--no-eink` to skip the panel, or a path to put the config directory
elsewhere:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi-setup | bash -s -- --no-eink /srv/now-spinning
```

With `--no-eink` the config the script writes has `[eink] enabled = false`. The
script leaves a config already in the directory as it is.

The config directory is the whole of the install: the caches (the files kept
between processes, such as the collection) and the journals (one account of each
record played) are written there, wherever the command is run from.

**Then exit and re-enter SSH.** The `uv` installer puts `~/.local/bin` on your
`PATH` through `~/.profile`, and the `audio` group applies at the next login.
Until then, `now-spinning` fails with `command not found`:

```bash
exit
ssh pi@now-spinning.local
```

## 4. Configure

### An ACRCloud project

ACRCloud is the identifier: the service asked what a clip, an excerpt of the
audio, is. At [console.acrcloud.com](https://console.acrcloud.com), create an
**Identification** project (Audio & Video Recognition) with:

| Setting                  | Value                                                                                    |
| ------------------------ | ---------------------------------------------------------------------------------------- |
| Audio Source             | **Recorded Audio**, since vinyl has surface noise. "Line-in" means clean digital streams |
| Audio Engine             | **[Audio Fingerprinting](https://en.wikipedia.org/wiki/Acoustic_fingerprint)**           |
| Buckets                  | **ACRCloud Music**                                                                       |
| 3rd Party ID Integration | none. Leave every box unchecked, because only the identifier's own metadata is read      |
| Include Works            | unchecked                                                                                |

The project's page lists the **Host**, **Access Key** and **Secret Key** that go
into `.env`.

### A Discogs token

Create a personal access token at
[discogs.com/settings/developers](https://www.discogs.com/settings/developers).
The collection it reads, the releases you own, is the token owner's, unless
`[discogs] usernames` lists others, which must then be public.

### On the Pi

Edit the files the setup script wrote into `~/now-spinning`:

- **`.env`** holds the secrets. They are read from this file alone.

  | Variable            | What goes in it                                               |
  | ------------------- | ------------------------------------------------------------- |
  | `ACR_ACCESS_KEY`    | The ACRCloud project's access key                             |
  | `ACR_ACCESS_SECRET` | The ACRCloud project's secret key                             |
  | `ACR_HOST`          | The project's host, such as `identify-us-west-2.acrcloud.com` |
  | `DISCOGS_TOKEN`     | The Discogs personal access token                             |

- **`config.toml`** holds everything else, with a comment on every setting. At
  minimum set `[audio] device` to a substring of your interface's name, found
  with:

  ```bash
  ~/.local/share/uv/tools/now-spinning/bin/python -m sounddevice
  ```

  `uv tool install` keeps the dependencies in that interpreter.

  Set `[webhook] url` once you have a receiver. Until then leave
  `[webhook] enabled = false`. The transitions, the changes of state such as
  idle to playing, are journaled either way.

## 5. Test in the foreground

Every command reads `config.toml` from the directory it runs in, so work from
the config directory:

```bash
cd ~/now-spinning
now-spinning -v
```

Put a record on and watch for state transitions and an identification, the
identifier naming the track. With `-v`, the levels print as well: the measured
signal strength in [dBFS](https://en.wikipedia.org/wiki/DBFS) that the
transitions are decided from. When transitions fire at the wrong time, compare
those levels against the `[turntable]` bounds in `config.toml`. An interface fed
a [phono](https://en.wikipedia.org/wiki/Phono_stage) signal rather than
[line level](https://en.wikipedia.org/wiki/Line_level) reads as idle throughout.

To keep the audio for a later replay, ask the running process for a recording
from a second terminal in the same directory:

```bash
now-spinning record 600
```

## 6. Install as a service

`now-spinning service-unit` prints a
[systemd](https://en.wikipedia.org/wiki/Systemd) unit for the install it is run
from, with your user, the absolute path of the executable, the config directory
and the config path filled in. From the config directory:

```bash
now-spinning service-unit | sudo tee /etc/systemd/system/now-spinning.service
sudo systemctl daemon-reload
sudo systemctl enable --now now-spinning
```

Run them again after an upgrade or a move, so systemd reads the rewritten file.

Follow the service's output with:

```bash
journalctl -u now-spinning -f
```

## 7. The e-ink panel

The setup script installed the drivers and enabled SPI, and the config it wrote
has `[eink] enabled = true`. SPI takes effect at the next reboot. Match the
panel in `config.toml`:

```toml
[eink]
enabled = true
driver = "epd13in3k"   # Waveshare's driver module for your exact panel
rotate = 0             # 0/90/180/270 to match how the panel is mounted
```

Reboot, restart the service, and watch `journalctl -u now-spinning -f` for the
panel to come up, or for the warning that it did not. A panel that cannot be
opened leaves the rest of the service running.

To check the panel on its own, paint a test frame:

```bash
panel=~/.local/share/uv/tools/now-spinning/bin/python
$panel -m now_spinning.notify.eink                      # the driver from config.toml
$panel -m now_spinning.notify.eink --driver epd13in3k   # try another driver
```

It prints the panel's size and paints the frame, or prints that the panel failed
to open and what to check. The frame stays up until something else paints.

To add the panel to an install made with `--no-eink`:

1. Install the extra:

   ```bash
   echo "RPi.GPIO; sys_platform == 'never'" >/tmp/overrides.txt
   uv tool install --force --overrides /tmp/overrides.txt "now-spinning[eink,web]"
   ```

   The override drops a package the driver library declares but never imports on
   a Pi, and which fails to build on a Pi 5.

2. Enable SPI with `sudo raspi-config nonint do_spi 0`.

3. Reboot.

4. Set `[eink] enabled = true`.

## 8. The web app

The [web app](web.md) shows what is playing, the panel, the history and the
collection to phones on the same network. Anyone on the network may use it. Set
`[web] enabled = true`, then from the config directory:

```bash
now-spinning web-unit | sudo tee /etc/systemd/system/now-spinning-web.service
sudo systemctl daemon-reload
sudo systemctl enable --now now-spinning-web
```

Open `http://now-spinning.local:8080` on a phone.

With `[web] port = 80` the address is `http://now-spinning.local`. The unit may
listen on port 80, and a `now-spinning web` run by hand may not.

## Updating later

On the Pi:

```bash
uv tool upgrade now-spinning
sudo systemctl restart now-spinning
sudo systemctl restart now-spinning-web   # where the web app is installed
```

An upgrade leaves the config directory untouched, because the package holds no
part of it.

To run a change that is not released, install from a checkout:

1. From your computer, `scripts/sync-to-pi` copies the checkout to
   `~/now-spinning-src` on the Pi.

2. On the Pi, point the command at it once:

   ```bash
   uv tool install --force --editable ~/now-spinning-src
   ```

3. After that, `scripts/deploy-to-pi` from your computer syncs, restarts the
   service, and verifies that the service runs from the checkout. It refuses
   while a record is playing, because a restart cuts the album session's journal
   short and resets the playhead, the tracked position within the side. Pass
   `--force` to restart anyway.

Both scripts reach `pi@now-spinning.local`, or the `user@host` in the
`NOW_SPINNING_PI` environment variable where it is set.

## On your own computer

The same package runs on a laptop, to replay a recorded side through the full
pipeline. It needs the PortAudio runtime and a config directory:

```bash
sudo apt install libportaudio2       # Linux only; macOS needs nothing
uv tool install now-spinning         # or: pipx install now-spinning
now-spinning init                    # writes config.toml and .env here
now-spinning --replay side-a.wav -v
```

`init` skips a file that exists. A replay fetches the collection and calls the
identifier like a live run, so fill in `.env` first. Pass `--loop` to repeat the
file.

## Appendix: in the code

- `scripts/pi-setup`: step 3, including the `--no-eink` edit of the config
- `scripts/pi-env`: the host and paths the Pi scripts share
- `scripts/sync-to-pi` and `scripts/deploy-to-pi`: updating from a checkout
- `now_spinning/install.py`: `init` and `service-unit`
- `now_spinning/templates/`: the starting `config.toml`, `.env` and unit
- `now_spinning/notify/eink/selftest.py`: the test frame
- `now_spinning/service.py`: the unset-clock warning and the systemd protocol
- `pyproject.toml`: the `eink` extra and the override it documents
