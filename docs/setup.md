# Setup

This guide takes a blank SD card to a running service on a Raspberry Pi.

## What you need

- **A Raspberry Pi** that runs Raspberry Pi OS Lite (64-bit) and has a USB port.
  The panel also needs the 40-pin GPIO header.
- **A USB audio interface** with a line-level analog input.
- **A phono preamp**, unless the turntable or the interface has one built in.
  Without one the signal is too quiet, and the turntable reads as idle while a
  record plays.
- **A Waveshare e-ink panel** (optional). The default is the
  [13.3" HAT (K)](<https://www.waveshare.com/wiki/13.3inch_e-Paper_HAT_(K)_Manual>).
  Another panel works if its Waveshare driver supports the same partial and
  four-gray refreshes.
- **An [ACRCloud](https://console.acrcloud.com) account**, which identifies the
  music.
- **A [Discogs](https://www.discogs.com) account** with your records in its
  collection.

Connect the turntable to the Pi:

```
turntable RCA → phono preamp, if needed → interface line in → USB → Pi
```

## 1. Flash the SD card

In [Raspberry Pi Imager](https://www.raspberrypi.com/software/), choose
**Raspberry Pi OS Lite (64-bit)**, under **Raspberry Pi OS (other)**. When asked
to apply OS customisation, set:

- the hostname `now-spinning`
- the username `pi` and a password
- your Wi-Fi credentials, unless the Pi is on Ethernet
- your time zone
- SSH enabled, under Services

Write the card, put it in the Pi, and power it on. After a minute, connect:

```bash
ssh pi@now-spinning.local
```

## 2. Install Now Spinning

On the Pi:

```bash
curl -LsSf https://raw.githubusercontent.com/TomerAberbach/now-spinning/main/scripts/pi-setup | bash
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

| Variable            | Value                                                         |
| ------------------- | ------------------------------------------------------------- |
| `ACR_ACCESS_KEY`    | The ACRCloud project's access key                             |
| `ACR_ACCESS_SECRET` | The ACRCloud project's secret key                             |
| `ACR_HOST`          | The project's host, such as `identify-us-west-2.acrcloud.com` |
| `DISCOGS_TOKEN`     | The Discogs token                                             |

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

The first start fetches your whole Discogs collection, which can take minutes.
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

Open `http://now-spinning.local:8080` on your phone. With `[web] port = 80`, the
address is `http://now-spinning.local`.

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
