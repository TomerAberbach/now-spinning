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
and `.env` from their examples if missing, and ensures your user is in the
`audio` group.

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

## Debugging a past session

Logs persist across reboots (`pi-setup.sh` enables persistent journald
storage; if your Pi was set up before that existed, re-run it once). To
pull a session's logs off the Pi, e.g. from your computer:

```bash
ssh pi@record-keeper.local journalctl -u record-keeper --since "-2h" > session.log
```

`--since`/`--until` take `"-2h"`-style offsets or `"2026-07-10 13:00"`
timestamps; `-b` limits to the current boot. For issues the logs can't
explain, re-run in the foreground with `-v --record session.wav`; the WAV
replays offline (`--file`) and can become a regression fixture
(see `examples/readme.md`).

## Updating later

From your computer:

```bash
scripts/sync-to-pi.sh
ssh pi@record-keeper.local sudo systemctl restart record-keeper
```
