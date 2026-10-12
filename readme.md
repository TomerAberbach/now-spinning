<h1 align="center">
  Now Spinning
</h1>

<div align="center">
  <a href="https://pypi.org/project/now-spinning">
    <img src="https://badgen.net/pypi/v/now-spinning" alt="version" />
  </a>
  <a href="https://github.com/TomerAberbach/now-spinning/actions/workflows/ci.yml">
    <img src="https://github.com/TomerAberbach/now-spinning/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" />
  </a>
  <a href="https://github.com/sponsors/TomerAberbach">
    <img src="https://img.shields.io/static/v1?label=Sponsor&message=%E2%9D%A4&logo=GitHub&color=%23fe8e86" alt="Sponsor" />
  </a>
</div>

<div align="center">
  Your turntable, but it knows what it's spinning.
</div>

## Features

01. Captures audio from a turntable via a line-level USB audio interface
02. Tracks the turntable's playback state (idle, needle-down, playing, temporary
    silence, run-out, stopped)
03. Identifies the music with the
    [ACRCloud Identification API](https://docs.acrcloud.com/reference/identification-api/identification-api),
    once per track rather than continuously. Between calls a local playhead
    advances side and track through the tracklist, and the identifier is called
    again only when the audio no longer matches it
04. Cross-references your [Discogs](https://www.discogs.com/) collection to
    resolve the exact record, side, and track, and re-fetches the collection
    when a record that matches nothing in it turns up
05. Measures how long each track plays, fills in tracklists that list no
    durations, and reports what to fix on Discogs (`durations-report`)
06. Learns from [MusicBrainz](https://musicbrainz.org/) what work each track is
    a recording of, so a cover of an orchestral piece is taken for the piece
    though the identifier credits the pianist and a title in Japanese finds the
    track listed in English, and learns track durations from a pressing filed
    there when Discogs lists none (optional)
07. POSTs a JSON payload to a webhook on every state transition (optional)
08. Shows now-playing (track, album, artist, side/track, next track, progress)
    on a Waveshare e-ink panel (optional)
09. Keeps a listening history, a line per track played, never pruned (optional)
10. Suggests what to put on next when a record finishes: the record that has
    gone longest unplayed among those most like the one that just played
    (optional)
11. Journals every album session, one file per record played, timed from when
    the process began, so a session can be read back later and replayed offline
    from a recorded WAV (optional)
12. Runs unattended on a Raspberry Pi as a systemd service, reporting readiness
    and liveness so a hung process gets restarted (optional)

## Hardware

A Raspberry Pi, a USB audio interface with a line-level RCA/analog input, and
optionally a Waveshare e-ink panel:

```
turntable RCA → (phono preamp, if needed) → interface line in → USB → Pi
```

The preamp is the part that's easy to miss. Most interfaces have no phono preamp
/ RIAA EQ, so the turntable must output line level through a built-in or inline
one. A bare phono signal is too quiet and bass-light, so it breaks the level
bounds.
[docs/hardware.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/hardware.md)
covers the rest, picking a panel included.

## Setup

[docs/setup.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/setup.md)
takes a blank SD card to a running service on the Pi, e-ink panel included.

You can also run it on your own machine, to replay a recorded side through the
full pipeline. That needs the PortAudio runtime `sounddevice` binds to, and a
config directory:

```bash
sudo apt install libportaudio2       # Linux only; macOS needs nothing
uv tool install now-spinning         # or: pipx install now-spinning
now-spinning init                    # writes config.toml and .env here
now-spinning --replay side-a.wav -v
```

`init` writes a `config.toml` documenting every setting, and the `.env` beside
it that holds your ACRCloud and Discogs credentials. That directory is the whole
of the install: the caches and the journals are written there too, wherever the
command is run from.

## Docs

- [docs/hardware.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/hardware.md)
  — the parts, the wiring, why line level is required, and picking a panel
- [docs/setup.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/setup.md)
  — blank SD card to running service, e-ink panel included, and updating later
- [docs/running.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/running.md)
  — the config directory and its sections, the command line, signals and the
  service
- [docs/audio-signal.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/audio-signal.md)
  — how audio is measured: blocks, in-band levels, the noise floor and block
  classification
- [docs/turntable.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/turntable.md)
  — the playback states, and the rule behind every transition
- [docs/identification.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/identification.md)
  — when the identifier is asked, the attempts, and what makes an answer stand
- [docs/playhead.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/playhead.md)
  — tracking the track between identifications: seeding, resumes, overruns,
  readings in doubt
- [docs/collection.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/collection.md)
  — what is fetched from Discogs and when, how a query is matched, and what
  MusicBrainz adds
- [docs/durations.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/durations.md)
  — published, observed, seeded and learned durations, and the
  `durations-report` command
- [docs/webhook.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/webhook.md)
  — the events, the payload and its fields, and what delivery guarantees
- [docs/eink.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/eink.md)
  — what the panel shows, when it refreshes, and how it sleeps
- [docs/history.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/history.md)
  — the listening history: the line kinds, their fields, and how to read them
- [docs/facts.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/facts.md)
  — what a side ends with: the groups, what decides which one, and what it
  refuses to say
- [docs/recommend.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/recommend.md)
  — what to play next when a record finishes, and what decides it
- [docs/journal.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/journal.md)
  — the journal every process writes: format, files, levels and every entry kind
- [docs/debugging.md](https://github.com/TomerAberbach/now-spinning/blob/main/docs/debugging.md)
  — reading a past session, re-running matching, replaying a recording, and the
  examples

## Contributing

Stars are always welcome!

For bugs and feature requests,
[create an issue](https://github.com/TomerAberbach/now-spinning/issues/new).

From a checkout, [`uv`](https://docs.astral.sh/uv/) does the rest:

```bash
uv sync                                  # runtime and dev dependencies
uv run now-spinning init                 # config.toml and .env in the checkout
scripts/test                             # the same tests CI runs
```

`scripts/format`, `scripts/lint`, `scripts/typecheck` and `scripts/test` are the
checks CI gates on, each taking its underlying tool's arguments.

## License

[MIT](https://github.com/TomerAberbach/now-spinning/blob/main/license) ©
[Tomer Aberbach](https://github.com/TomerAberbach)
