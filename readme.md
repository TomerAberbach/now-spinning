<h1 align="center">
  Record Keeper
</h1>

<div align="center">
  Turn a vinyl listening session into structured now-playing events.
</div>

## Features

Record Keeper...

1. Runs on a Raspberry Pi
2. Captures audio from a turntable via a line-level USB audio interface
3. Determines the turntable's playback state (idle, needle-down, playing,
   between-tracks, run-out groove, stopped)
4. Identifies the music with the
   [ACRCloud Identification API](https://docs.acrcloud.com/reference/identification-api/identification-api)
5. Cross-references your [Discogs](https://www.discogs.com/) collection to
   resolve the exact record, side, and track
6. POSTs a JSON payload to a webhook on every state transition

## Hardware

Use any USB audio interface with a line-level RCA/analog input. Most interfaces
have no phono preamp / RIAA EQ, so your turntable must output line level via a
built-in or inline preamp. A bare phono signal is too quiet and bass-light; it
breaks the level thresholds.

Wiring: turntable RCA → (phono preamp, if needed) → interface line in → USB → Pi.

## Install

This project uses [`uv`](https://docs.astral.sh/uv/) to manage dependencies and
environments.

```bash
# Create .venv and install runtime deps
uv sync
```

On Linux/Raspberry Pi you also need the PortAudio runtime that `sounddevice`
binds to:

```bash
sudo apt install libportaudio2
```

## Configure

```bash
cp config.example.toml config.toml   # non-secret settings
cp .env.example .env                 # secrets (never commit this)
```

Edit `config.toml` (device, thresholds, webhook URL) and `.env`:

- `ACR_ACCESS_KEY`, `ACR_ACCESS_SECRET`, `ACR_HOST` — from your ACRCloud
  *Identification* project (`console.acrcloud.com`). Use your project's region
  host, e.g. `identify-eu-west-1.acrcloud.com`.
- `DISCOGS_TOKEN` — a personal access token from
  `discogs.com/settings/developers`.

Key `config.toml` settings:

| Section     | Setting                   | Meaning                                         |
|-------------|---------------------------|-------------------------------------------------|
| `[audio]`   | `device`                  | Substring matched against input device names    |
| `[state]`   | `silence_threshold_dbfs`  | Below this level is "quiet"                      |
| `[state]`   | `music_threshold_dbfs`    | Above this level is "music"                      |
| `[state]`   | `inter_track_max_silence` | Gap longer than this is no longer between-tracks |
| `[discogs]` | `match_threshold`         | Fuzzy-match floor (0–1) to accept a track        |
| `[webhook]` | `url`                     | Where transition payloads are POSTed             |

## Run

```bash
# Live capture from the configured device:
uv run record-keeper --config config.toml

# Offline: replay a recorded WAV through the full pipeline:
uv run record-keeper --config config.toml --file side-a.wav -v
```

Find your device first with:

```bash
uv run python -m sounddevice    # lists inputs; note your interface's name
```

## Webhook payload

Every accepted transition POSTs JSON like:

```json
{
  "event": "playing",
  "prev_state": "needle_down",
  "occurred_at": "2026-06-29T21:30:00Z",
  "now_playing": {
    "artist": "…",
    "release_title": "…",
    "discogs_release_id": 123456,
    "side": "A",
    "track_position": "A2",
    "track_index": 2,
    "track_title": "…",
    "play_offset_ms": 45000,
    "duration_ms": 222000,
    "acrid": "…",
    "match_score": 0.93,
    "cover_image": "https://…",
    "external": { "spotify": "…", "discogs": "…" }
  }
}
```

For non-playing states (`idle`, `stopped`, `run_out_groove`) `now_playing` is
`null` or carries the last-known context. Delivery uses a background
retry/backoff queue.

## Run as a service (Raspberry Pi)

```bash
sudo cp systemd/record-keeper.service /etc/systemd/system/
# edit User/WorkingDirectory/ExecStart paths to match your setup
sudo systemctl daemon-reload
sudo systemctl enable --now record-keeper
journalctl -u record-keeper -f
```

The service user must be in the `audio` group.
