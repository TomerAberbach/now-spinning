# Setup: from blank SD card to running service

Have the parts to hand before you start: [hardware.md](hardware.md) covers what
to buy and how to wire it. A script in `scripts/` does the work of every step
marked **[script]**.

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
4. Write, eject, and insert the card into the Pi.

## 2. Boot and connect

Plug in the USB audio interface, power the Pi, wait a minute, then:

```bash
ssh pi@now-spinning.local
```

## 3. Copy the code to the Pi **[script]**

From your computer, in the repo root:

```bash
scripts/sync-to-pi                 # defaults to pi@now-spinning.local
scripts/sync-to-pi pi@other-host   # or specify the target
```

This rsyncs the repo to `~/now-spinning` on the Pi, applying `.gitignore` as
exclude rules: `config.toml`, `.env`, `.venv`, and the caches stay on your
computer, and the Pi's own config and secrets stay untouched. Re-run it after
any code change.

## 4. Set up the Pi **[script]**

On the Pi:

```bash
cd ~/now-spinning
scripts/pi-setup
```

This installs `libportaudio2` and `uv`, runs `uv sync`, creates `config.toml`
and `.env` from their examples if missing, ensures your user is in the `audio`
group, and sets up the e-ink display (see below). Pass `--no-eink` to skip the
display:

```bash
scripts/pi-setup --no-eink
```

**Then exit and re-enter SSH.** The `uv` installer puts `uv` on your `PATH` via
`~/.profile`, which takes effect only on a new login shell. Until then, every
`uv` command fails with `bash: uv: command not found`:

```bash
exit
ssh pi@now-spinning.local
cd ~/now-spinning
```

Run every later `uv` command from `~/now-spinning`. `uv run` finds the project's
virtualenv through the `pyproject.toml` in the current directory, and from
anywhere else it falls back to the system Python and fails with
`No module named ...`.

## 5. Configure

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

Edit the files the setup script created:

- **`.env`** (secrets): `ACR_ACCESS_KEY`, `ACR_ACCESS_SECRET`, `ACR_HOST` (from
  the ACRCloud project above, e.g. `identify-us-west-2.acrcloud.com`) and
  `DISCOGS_TOKEN` (from `discogs.com/settings/developers`).

- **`config.toml`** (non-secrets): at minimum `[audio] device`, and
  `[webhook] url` once you have a receiver. Until then set
  `[webhook] enabled = false`, because the transitions are journaled either way.
  Find your interface's device name with:

  ```bash
  uv run python -m sounddevice
  ```

## 6. Test in the foreground

With the turntable playing:

```bash
uv run now-spinning --config config.toml -v
```

Watch for state transitions and a successful identification. With `-v`, a
`level=… floor=…` line prints every second. When transitions fire at the wrong
time, compare those numbers against the `[turntable]` bounds in `config.toml`.
The interface must receive line-level audio: a bare phono signal is too quiet
and breaks the level bounds (see [hardware.md](hardware.md)).

### Debugging misbehaving state detection

Capture a session to a WAV while running live:

```bash
uv run now-spinning --config config.toml -v --record session.wav
```

Then copy it to your computer
(`scp pi@now-spinning.local:now-spinning/session.wav .`) and replay the same
session through the full pipeline without the hardware:

```bash
uv run now-spinning --config config.toml -v --file session.wav
```

## 7. Install as a service **[script]**

On the Pi:

```bash
scripts/pi-install-service
```

This installs `systemd/now-spinning.service` (with your user and repo path
substituted in), enables it at boot, and starts it. Follow logs with:

```bash
journalctl -u now-spinning -f
```

## e-ink now-playing display

`pi-setup` sets up a Waveshare e-ink panel by default: it enables SPI, installs
the C toolchain `lgpio` compiles against, and syncs the `eink` extra, which
contains Pillow, the GPIO/SPI packages and Waveshare's `waveshare_epd` driver.
`config.example.toml` ships `[eink] enabled = true`, so the `config.toml` it
copies has the display on. Run `scripts/pi-setup --no-eink` to skip all of that
and leave the display off.

`[tool.uv.sources]` pins the driver to a commit of Waveshare's e-Paper repo,
since they publish it to no index. It is an ordinary locked dependency even so:
`uv sync --extra eink` keeps it, and a later `uv sync` without the extra removes
it.

All that's left is matching the panel in `config.toml`:

```toml
[eink]
enabled = true
driver = "epd13in3k"   # the waveshare_epd module for your exact panel
rotate = 0             # 0/90/180/270 to match how the panel is mounted
```

See [hardware.md](hardware.md#e-ink-panel) for picking `driver` and `rotate`,
and for how Now Spinning protects the panel while it runs. Reboot to apply SPI,
then restart the service and watch `journalctl -u now-spinning -f` for the panel
to come up, or for the warning that explains why it didn't.

To check the panel directly, draw a test frame:

```bash
uv run python -m now_spinning.notify.eink            # uses config.toml's driver
uv run python -m now_spinning.notify.eink --driver epd13in3k   # try another
```

It prints the panel size and paints the frame, or explains why the panel failed
to open.

## Debugging a past session

Every process writes session journals: one JSONL entry per thing that happened,
on the audio's own time base, including every ACR request and response and every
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
once. Those logs render the same records:

```bash
ssh pi@now-spinning.local journalctl -u now-spinning --since "-2h" > session.log
```

`--since`/`--until` take `"-2h"`-style offsets or `"2026-07-10 13:00"`
timestamps, and `-b` limits to the current boot.

The journal reconstructs everything but the audio. To answer a question about
the level measurement itself, or about what ACR was given, record the next
session with `--record` as in step 6. That WAV replays offline through `--file`,
and can become a regression example (see `examples/readme.md`).

## Updating later

From your computer:

```bash
scripts/sync-to-pi
ssh pi@now-spinning.local sudo systemctl restart now-spinning
```
