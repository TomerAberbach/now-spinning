# Setup: from blank SD card to running service

End-to-end guide for deploying Record Keeper to a Raspberry Pi. Steps marked
**[script]** are automated by a script in `scripts/`.

## 1. Flash the SD card (on your computer)

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/)
(`brew install --cask raspberry-pi-imager` on macOS):

1. **OS:** Raspberry Pi OS Lite (64-bit) — no desktop needed. In the Imager
   it's under **Raspberry Pi OS (other)** → **Raspberry Pi OS Lite (64-bit)**.
2. **Storage:** your SD card.
3. When prompted to apply OS customisation, say yes and set:
   - hostname: `record-keeper`
   - username `pi` + a password
   - your Wi-Fi credentials (skip if using Ethernet)
   - **enable SSH** (Services tab)
4. Write, eject, and insert the card into the Pi.

## 2. Boot and connect

Plug in the USB audio interface, power the Pi, wait a minute, then:

```bash
ssh pi@record-keeper.local
```

## 3. Copy the code to the Pi **[script]**

From your computer, in the repo root:

```bash
scripts/sync-to-pi.sh                 # defaults to pi@record-keeper.local
scripts/sync-to-pi.sh pi@other-host   # or specify the target
```

This rsyncs the repo to `~/record-keeper` on the Pi, applying `.gitignore` as
rsync exclude rules, so `config.toml`, `.env`, `.venv`, and caches never
leave this machine and it never touches the Pi's own config and secrets.
Re-run it after any code change.

## 4. Set up the Pi **[script]**

On the Pi:

```bash
cd ~/record-keeper
scripts/pi-setup.sh
```

This installs `libportaudio2` and `uv`, runs `uv sync`, creates `config.toml`
and `.env` from their examples if missing, ensures your user is in the `audio`
group, and sets up the e-ink display (see below). Pass `--no-eink` to skip the
display:

```bash
scripts/pi-setup.sh --no-eink
```

**Then exit and re-enter SSH.** The `uv` installer puts `uv` on your `PATH`
via `~/.profile`, which takes effect only on a new login shell; without it,
later `uv` commands fail with `bash: uv: command not found`:

```bash
exit
ssh pi@record-keeper.local
cd ~/record-keeper
```

Run all following `uv` commands from `~/record-keeper`; `uv run` finds the
project's virtualenv via the `pyproject.toml` in the current directory and
falls back to the system Python (`No module named ...`) anywhere else.

## 5. Configure

### ACRCloud project

At [console.acrcloud.com](https://console.acrcloud.com), create an
**Identification** project (Audio & Video Recognition) with:

| Setting                  | Value                                                                                     |
|--------------------------|-------------------------------------------------------------------------------------------|
| Audio Source             | **Recorded Audio** — vinyl has surface noise; "Line-in" means clean digital streams/files |
| Audio Engine             | **Audio Fingerprinting**                                                                   |
| Buckets                  | **ACRCloud Music**                                                                         |
| 3rd Party ID Integration | none — leave all unchecked; the payload carries ACR + Discogs metadata only               |
| Include Works            | unchecked                                                                                  |

The created project lists the **Host**, **Access Key**, and **Secret Key**
that go into `.env` below.

### On the Pi

Edit the two files the setup script created:

- **`.env`** (secrets): `ACR_ACCESS_KEY`, `ACR_ACCESS_SECRET`, `ACR_HOST`
  (from the ACRCloud project above, e.g. `identify-eu-west-1.acrcloud.com`)
  and `DISCOGS_TOKEN` (from `discogs.com/settings/developers`).
- **`config.toml`** (non-secrets): at minimum `[audio] device`, and
  `[webhook] url` once you have a receiver — leave `url` commented out to log
  payloads to the terminal instead of POSTing, useful while testing. Find your
  interface's device name with:

  ```bash
  uv run python -m sounddevice
  ```

## 6. Test in the foreground

With the turntable playing:

```bash
uv run record-keeper --config config.toml -v
```

Watch for state transitions and a successful identification. With `-v`, a
`level=… floor=…` line prints every second; compare those numbers against the
`[state]` thresholds in `config.toml` when transitions fire at the wrong time.
Reminder: the interface must receive **line-level** audio; a bare phono signal
is too quiet and breaks the level thresholds (see the readme's Hardware section).

### Debugging misbehaving state detection

Capture a session to a WAV while running live:

```bash
uv run record-keeper --config config.toml -v --record session.wav
```

Then copy it to your computer (`scp pi@record-keeper.local:record-keeper/session.wav .`)
and replay the exact session through the full pipeline off-hardware:

```bash
uv run record-keeper --config config.toml -v --file session.wav
```

## 7. Install as a service **[script]**

On the Pi:

```bash
scripts/pi-install-service.sh
```

This installs `systemd/record-keeper.service` (with your user and repo path
substituted in), enables it at boot, and starts it. Follow logs with:

```bash
journalctl -u record-keeper -f
```

## e-ink now-playing display

`pi-setup.sh` sets up a Waveshare e-ink panel by default: it installs Pillow
(the `eink` extra), enables SPI, installs the GPIO/SPI deps and Waveshare's
`waveshare_epd` driver library (from their e-Paper repo, since it isn't on
PyPI). `[eink] enabled` defaults to on in `config.toml`. Run
`scripts/pi-setup.sh --no-eink` to skip all of that and leave the display off.

These driver/GPIO packages aren't in `pyproject.toml`, so a later `uv sync`
prunes them; re-running `pi-setup.sh` reinstalls them.

All that's left is matching the panel in `config.toml`:

```toml
[eink]
enabled = true
driver = "epd13in3k"   # the waveshare_epd module for your exact panel
rotate = 0             # 0/90/180/270 to match how the panel is mounted
```

`driver` must name the `waveshare_epd` module for your panel; a wrong or missing
one logs a warning and disables the display rather than crashing, so it's safe
to iterate. Reboot to apply SPI, then restart the service and watch
`journalctl -u record-keeper -f` for the panel to come up (or the warning).

To check the panel directly, draw a test frame (audio's `python -m sounddevice`
for the display):

```bash
uv run python -m record_keeper.notify.eink            # uses config.toml's driver
uv run python -m record_keeper.notify.eink --driver epd13in3k   # try another
```

It prints the panel size and paints a test frame, or explains why the panel
couldn't be opened.

### Panel care

Following the [Waveshare 13.3inch e-Paper HAT (K)
manual](https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual), Record
Keeper protects the panel automatically, with nothing to configure:

- **Sleeps when idle.** A panel held powered sits in a high-voltage state the
  manual warns "will damage the e-Paper and cannot be repaired." So once a
  screen has been static for ~3 minutes (long enough to outlast track gaps and
  side flips) it deep-sleeps; the shown image stays visible. Idle is the usual
  state, so the panel is usually asleep.
- **Re-draws twice a day.** A sleeping static screen is refreshed every 12 h so
  it can't burn in (the manual asks for a refresh at least every 24 h).
- **Blanks on shutdown.** On `Ctrl+C` / `systemctl stop` it cycles the panel
  fully clean (a few black/white passes) and sleeps, so no ghost is left for
  storage. Shutdown then takes ~15–30 s: expected, not a hang.
- **Parks the SPI chip select.** Sleeping cuts the panel's supply, but the Pi's
  SPI driver leaves its chip select (GPIO 8) driven at 3.3 V, which back-feeds
  the powered-down controller through the pin's protection diode and drifts the
  screen to a mottled gray over a few minutes. Record Keeper drives the pin low
  whenever the panel sleeps, using `pinctrl` (or `raspi-gpio` on older Pi OS);
  both ship with Raspberry Pi OS. Without them the display still works; it just
  grays while idle, which the next refresh undoes.

**Progress-bar rate (`progress_refresh_s`).** The bar advances by flash-free
partial refreshes, which the manual exempts from its 180 s interval, but every
refresh counts toward the panel's ~1,000,000-refresh rated life. At 30 s that's
decades of normal listening; 10 s is still fine (a few years of heavy use).
Avoid very low values (e.g. 3 s) on an always-on build: heavy use could reach
the rated life within a year or two, and the panel needs a clean-up
full-refresh flash every ~1 minute. 15–30 s is the best balance.

The setting is a floor, not a fixed rate. A long track's ticks are spaced out
so they fit the run of partial refreshes allowed between clean-up flashes —
otherwise a side-long piece flashes partway through, with nothing on screen
having changed. Tracks short enough to fit tick at the configured rate.

A ghosted panel (faint retained image) is almost always recoverable retention,
not permanent burn-in. Deep-clean it:

```bash
uv run python -m record_keeper.notify.eink --clear
```

Keep the panel indoors at room temperature: its rated operating range is
**0–40 °C**. Below freezing it won't refresh cleanly (Waveshare says to let it
sit at ~25 °C for 6 hours first), and direct sunlight/UV permanently damages
the film.

## Debugging a past session

Every run writes a session journal — one JSONL record per thing that happened,
on the audio's own time base, including every ACR request and response and
every decision the tracker made. It is written whatever the log level, so a
session that misbehaved is diagnosable without having anticipated it. Pull the
newest one off the Pi:

```bash
scp "pi@record-keeper.local:record-keeper/journals/$(
  ssh pi@record-keeper.local ls -t record-keeper/journals | head -1)" .
```

See journal.md for the record kinds; `jq -r 'select(.kind != "levels")'` gives
a readable session summary.

Terminal logs persist across reboots too (`pi-setup.sh` enables persistent
journald storage; if your Pi was set up before that existed, re-run it once),
and are a rendering of the same records:

```bash
ssh pi@record-keeper.local journalctl -u record-keeper --since "-2h" > session.log
```

`--since`/`--until` take `"-2h"`-style offsets or `"2026-07-10 13:00"`
timestamps; `-b` limits to the current boot.

Audio is the one thing the journal can't reconstruct. For questions about the
level measurement itself, or about what ACR was given, re-run with
`-v --record session.wav`; the WAV replays offline (`--file`) and can become a
regression fixture (see `examples/readme.md`).

## Updating later

From your computer:

```bash
scripts/sync-to-pi.sh
ssh pi@record-keeper.local sudo systemctl restart record-keeper
```
