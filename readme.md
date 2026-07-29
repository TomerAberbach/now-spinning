<h1 align="center">
  Record Keeper
</h1>

<div align="center">
  <a href="https://github.com/TomerAberbach/record-keeper/actions/workflows/ci.yml">
    <img src="https://github.com/TomerAberbach/record-keeper/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" />
  </a>
  <a href="https://github.com/sponsors/TomerAberbach">
    <img src="https://img.shields.io/static/v1?label=Sponsor&message=%E2%9D%A4&logo=GitHub&color=%23fe8e86" alt="Sponsor" />
  </a>
</div>

<div align="center">
  Your turntable, but it knows what it's playing.
</div>

## Features

Record Keeper:

1. Captures audio from a turntable via a line-level USB audio interface
2. Tracks the turntable's playback state (idle, needle-down, playing,
   temporary silence, run-out groove, stopped)
3. Identifies the music with the
   [ACRCloud Identification API](https://docs.acrcloud.com/reference/identification-api/identification-api),
   once per track rather than continuously. Between calls a local playhead
   advances side and track through the tracklist, and ACR is asked again only
   when the audio stops agreeing with it
4. Cross-references your [Discogs](https://www.discogs.com/) collection to
   resolve the exact record, side, and track, and re-fetches the collection
   when a record it doesn't recognize turns up
5. Measures how long each track actually plays, fills in tracklists that list
   no durations, and reports back what to fix on Discogs
   (`--durations-report`)
6. POSTs a JSON payload to a webhook on every state transition (optional)
7. Shows now-playing (track, album, artist, side/track, next track, progress)
   on a Waveshare e-ink panel (optional)
8. Journals every run, one file per record played, on the audio's own time
   base, so you can read a session back later and replay it offline from a
   recorded WAV (optional)
9. Runs unattended on a Raspberry Pi as a systemd service, reporting readiness
   and liveness so a hung run gets restarted (optional)

## Hardware

A Raspberry Pi, a USB audio interface with a line-level RCA/analog input, and
optionally a Waveshare e-ink panel:

```
turntable RCA → (phono preamp, if needed) → interface line in → USB → Pi
```

The preamp is the part people miss. Most interfaces have no phono preamp / RIAA
EQ, so the turntable must output line level through a built-in or inline one. A
bare phono signal is too quiet and bass-light, and it breaks the level
thresholds. [docs/hardware.md](docs/hardware.md) covers the rest: picking a
panel, and how Record Keeper refreshes and sleeps it to avoid burn-in.

## Setup

[docs/setup.md](docs/setup.md) takes a blank SD card to a running service on the
Pi, e-ink panel included.

You can also run it on your own machine, to replay a recorded side through the
full pipeline. That needs [`uv`](https://docs.astral.sh/uv/), the PortAudio
runtime `sounddevice` binds to, and the two config files:

```bash
uv sync
sudo apt install libportaudio2       # Linux only; macOS needs nothing
cp config.example.toml config.toml   # non-secret settings
cp .env.example .env                 # secrets (never commit this)
uv run record-keeper --config config.toml --file side-a.wav -v
```

`config.example.toml` documents every setting; `.env` holds your ACRCloud and
Discogs credentials.

## Docs

- [docs/hardware.md](docs/hardware.md) — the parts, the wiring, picking an
  e-ink panel, and panel care
- [docs/setup.md](docs/setup.md) — blank SD card to running service, e-ink
  panel included, plus how to debug a past session
- [docs/state-machine.md](docs/state-machine.md) — the detection: states,
  transition rules, and when ACR is called
- [docs/webhook.md](docs/webhook.md) — the payload, its fields, and what it
  guarantees about delivery
- [docs/journal.md](docs/journal.md) — the session journal every run writes:
  format, record kinds, message style

## Contributing

Stars are always welcome!

For bugs and feature requests,
[create an issue](https://github.com/TomerAberbach/record-keeper/issues/new).

## License

[MIT](https://github.com/TomerAberbach/record-keeper/blob/main/license) ©
[Tomer Aberbach](https://github.com/TomerAberbach)
