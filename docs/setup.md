# Setup

This guide takes a blank SD card to a running service on a Raspberry Pi.

## What you need

- **A Raspberry Pi** that runs Raspberry Pi OS Lite (64-bit) and has a USB port.
  The panel also needs the 40-pin GPIO header. Other Linux machines and Macs can
  run Now Spinning, but this guide and its install script cover only a Pi.
- **A USB audio interface** with a line-level analog input.
- **A phono preamp**, unless the turntable or the interface has one built in.
  Without one the signal is too quiet, and the turntable reads as idle while a
  record plays.
- **A Waveshare e-ink panel** (optional). The default is the
  [13.3" HAT (K)](<https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual>).
  Another panel works if its Waveshare driver supports the same partial and
  four-gray refreshes.
- **An [ACRCloud](https://console.acrcloud.com) account**, which identifies the
  music. It is free for a 14-day trial, then charges for each request.
- **A [Discogs](https://www.discogs.com) account** with your records in its
  collection.

Connect the turntable to the Pi:

```
turntable RCA → phono preamp, if needed → interface line in → USB → Pi
```

If you have a panel, attach it while the Pi is unplugged. Either press the HAT
onto the 40-pin header, or connect it with the cable that came with it,
following the pin table in Waveshare's manual.

## 1. Flash the SD card

In [Raspberry Pi Imager](https://www.raspberrypi.com/software/), choose
**Raspberry Pi OS Lite (64-bit)**, under **Raspberry Pi OS (other)**. In the
**Customisation** step, set:

- the hostname `now-spinning`
- the username `pi` and a password
- your Wi-Fi credentials, unless the Pi is on Ethernet
- your time zone
- SSH enabled, under **Remote Access**

Write the card, put it in the Pi, and power it on. After a minute, connect:

```bash
ssh pi@now-spinning.local
```

## 2. Install Now Spinning

On the Pi:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi/setup | bash
```

This installs Now Spinning and what it depends on, and writes its config
directory at `~/now-spinning`. To skip the panel, end the command with
`bash -s -- --no-eink` instead of `bash`.

Then reboot and reconnect, so the new permissions and the panel's connection
take effect:

```bash
sudo reboot
```

## 3. Get the keys

**ACRCloud.** In the [console](https://console.acrcloud.com), create an
**Identification** project (Audio & Video Recognition) with these settings:

| Setting                  | Value                |
| ------------------------ | -------------------- |
| Audio Source             | Recorded Audio       |
| Audio Engine             | Audio Fingerprinting |
| Buckets                  | ACRCloud Music       |
| 3rd Party ID Integration | None                 |
| Include Works            | Unchecked            |

**Discogs.** Create a personal access token in your
[developer settings](https://www.discogs.com/settings/developers).

Put the keys in `~/now-spinning/.env`:

| Variable                 | Value                                                         |
| ------------------------ | ------------------------------------------------------------- |
| `ACRCLOUD_ACCESS_KEY`    | The ACRCloud project's access key                             |
| `ACRCLOUD_ACCESS_SECRET` | The ACRCloud project's secret key                             |
| `ACRCLOUD_HOST`          | The project's host, such as `identify-us-west-2.acrcloud.com` |
| `DISCOGS_TOKEN`          | The Discogs token                                             |

## 4. Configure

`~/now-spinning/config.toml` has a comment on every setting. Check these:

- **`[audio] device`**: part of your audio interface's name. List the names
  with:

  ```bash
  ~/.local/share/uv/tools/now-spinning/bin/python -m sounddevice
  ```

- **`[eink]`**: set `driver` to the Waveshare driver for your panel, and
  `rotate` to match how it is mounted.

- **`[home]`**: your location, for distances such as how far away a record was
  pressed (optional).

## 5. Try it

```bash
cd ~/now-spinning
now-spinning -v
```

The first start fetches your whole Discogs collection before it listens. That
takes about 10 minutes for 300 records. A start after the Pi has been off for
more than a few hours fetches it again.

Then put a record on. Within about 15 seconds of the music starting, a line
names the track. If none does, see [troubleshooting](usage.md#troubleshooting).
Press `Ctrl+C` to stop.

## 6. Run it as a service

A service starts with the Pi and restarts after a failure. From
`~/now-spinning`:

```bash
now-spinning service-unit | sudo tee /etc/systemd/system/now-spinning.service
sudo systemctl daemon-reload
sudo systemctl enable --now now-spinning
```

## 7. Turn on the web app (optional)

The [web app](usage.md#the-web-app) has no login, so anyone on your network can
use it. Set `[web] enabled = true` in `config.toml`, then from `~/now-spinning`:

```bash
now-spinning web-unit | sudo tee /etc/systemd/system/now-spinning-web.service
sudo systemctl daemon-reload
sudo systemctl enable --now now-spinning-web
```

Open `http://now-spinning.local` on your phone.

To run `now-spinning` yourself later, stop the service first with
`sudo systemctl stop now-spinning`, because only one can use the turntable.

## Updating

```bash
uv tool upgrade now-spinning
sudo systemctl restart now-spinning
sudo systemctl restart now-spinning-web   # if you turned on the web app
```

Your config directory is left as it is. If an update changes the service files,
repeat the commands in steps 6 and 7.

## Adding a panel later

If you installed with `--no-eink`, run the command in step 2 again without it.
Your config directory is left as it is. Then set `[eink] enabled = true` in
`config.toml` and reboot.

## Backing up

Your history can't be recreated, and SD cards fail, so keep a copy on another
machine. From a Mac or Linux computer:

```bash
ssh pi@now-spinning.local '~/.local/bin/now-spinning -c now-spinning/config.toml backup -' > now-spinning-$(date +%F).tar.gz
```

The file holds your history, the durations measured as your records played, and
`config.toml`. It leaves out the keys in `.env`, so keep those somewhere safe or
get new ones when you need them. Keep the file private if your webhook's URL is
secret, because `config.toml` holds it. The service can keep running.

If a USB stick or a network drive is mounted on the Pi,
`now-spinning backup /path/to/drive` writes a dated file there instead.

### Restoring

On a new SD card, follow this guide through [step 3](#3-get-the-keys). Then copy
the backup to the Pi from your computer:

```bash
scp now-spinning-2026-12-12.tar.gz pi@now-spinning.local:
```

On the Pi, restore it before you play a record:

```bash
cd ~/now-spinning
now-spinning restore ~/now-spinning-2026-12-12.tar.gz
```

Your settings come back too, so skip step 4 and go on from [step 5](#5-try-it).
The `config.toml` that was there is kept beside it as
`config.toml.before-restore`.

If the service is already installed, stop it before restoring, and restart the
Pi after:

```bash
sudo systemctl stop now-spinning
```

A restore never overwrites history or measured durations. If the Pi already has
different ones, the restore changes nothing and lists the files to move away.
What you move away isn't merged with the backup.

## Uninstalling

```bash
sudo systemctl disable --now now-spinning now-spinning-web
sudo rm /etc/systemd/system/now-spinning.service /etc/systemd/system/now-spinning-web.service
sudo systemctl daemon-reload
uv tool uninstall now-spinning
```

If you never turned on the web app, leave out `now-spinning-web` and its file.
Your config directory stays until you delete `~/now-spinning`.
