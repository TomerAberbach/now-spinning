# Running

A process is one invocation of `now-spinning`, from start to exit.

## The config directory

The directory holding `config.toml` is the whole of the install. Every relative
path in the config is resolved against that directory, and the secrets are read
from the `.env` beside it. The working directory is never read, so a process
started from anywhere with `--config` writes the same files.

```
now-spinning/
  config.toml      # every setting, with a comment on each
  .env             # the secrets alone
  cache/           # the collection, observed durations, works and places
  journals/        # the journals: one account of each record played
  history/         # the history: a line per track played, a file per month
```

`now-spinning init` writes `config.toml` and `.env` from templates and skips a
file that exists. The config lists every setting, so it is the reference for
defaults. A section's `enabled` turns its optional feature on and defaults off,
and the written config is the recommendation of what to turn on.

`.env` holds the keys for the identifier, ACRCloud, the service asked what a
clip of audio is, and for Discogs, where the collection, the releases you own,
is read from:

| Variable            | What it is                                                               |
| ------------------- | ------------------------------------------------------------------------ |
| `ACR_ACCESS_KEY`    | The ACRCloud project's access key                                        |
| `ACR_ACCESS_SECRET` | The ACRCloud project's secret key                                        |
| `ACR_HOST`          | The project's region host. Defaults to `identify-us-west-2.acrcloud.com` |
| `DISCOGS_TOKEN`     | A Discogs personal access token                                          |

## The sections

`config.toml` follows the signal's path.

| Section         | What it controls                                                                                                                                 | Document                               |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------- |
| `cache_dir`     | Where every cache is kept                                                                                                                        | [collection.md](collection.md)         |
| `units`         | How every distance is written: `imperial` for miles or `metric` for kilometers                                                                   | [facts.md](facts.md)                   |
| `[home]`        | Where the turntable is, which distances are measured from (optional)                                                                             | [facts.md](facts.md)                   |
| `[audio]`       | The audio device, [sample rate](<https://en.wikipedia.org/wiki/Sampling_(signal_processing)>), block length, and the clip sent to the identifier | [audio-signal.md](audio-signal.md)     |
| `[turntable]`   | The level bounds and the durations that conclude each state                                                                                      | [turntable.md](turntable.md)           |
| `[identify]`    | The confidence bars, attempts and overrun that decide when to identify                                                                           | [identification.md](identification.md) |
| `[discogs]`     | Whose collections to merge, how often to fetch, and how closely a title must agree                                                               | [collection.md](collection.md)         |
| `[musicbrainz]` | Learning each track's work, the composition it records, and learning durations (optional)                                                        | [collection.md](collection.md)         |
| `[webhook]`     | Posting every playback event (a playback or track starting or ending) to a URL (optional)                                                        | [webhook.md](webhook.md)               |
| `[eink]`        | The panel, its driver, rotation and refresh rate (optional)                                                                                      | [eink.md](eink.md)                     |
| `[history]`     | The listening history, a line per track played (optional)                                                                                        | [history.md](history.md)               |
| `[suggest]`     | Suggesting the next record when a record ends (optional, needs the history)                                                                      | [suggestions.md](suggestions.md)       |
| `[facts]`       | A fact about the record when a side ends (optional)                                                                                              | [facts.md](facts.md)                   |
| `[web]`         | The web app and its port (optional)                                                                                                              | [web.md](web.md)                       |
| `[clips]`       | Saving the clip of each failed identify attempt (optional)                                                                                       | [identification.md](identification.md) |
| `[journal]`     | The journal files, how many to keep, and the level trace                                                                                         | [journal.md](journal.md)               |

The process validates the config on load, so on a contradiction such as a
webhook enabled without a URL it refuses to start rather than misbehaving.

## The command line

```
now-spinning [-c PATH] [-v] [--replay PATH [--loop]]
now-spinning [-c PATH] record SECONDS
now-spinning [-c PATH] snapshot [JOURNAL]
now-spinning [-c PATH] watch
now-spinning [-c PATH] renew NAME
now-spinning [-c PATH] next-screen
now-spinning [-c PATH] set-screen NAME
now-spinning [-c PATH] queue-screen NAME
now-spinning [-c PATH] unqueue-screen
now-spinning [-c PATH] init
now-spinning [-c PATH] service-unit
now-spinning [-c PATH] web
now-spinning [-c PATH] web-unit
now-spinning [-c PATH] [-v] durations-report
```

The default mode is a run: a process over a live or replayed audio source. The
subcommands do one thing and exit.

| Flag or command       | What it does                                                                                                                                                                             |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `-c`, `--config PATH` | The config file. Defaults to `config.toml` in the working directory                                                                                                                      |
| `-v`, `--verbose`     | Show debug-level journal entries on the terminal, including the level trace. The files are unaffected                                                                                    |
| `--replay PATH`       | Replay a recorded [WAV](https://en.wikipedia.org/wiki/WAV) through the full pipeline instead of reading the audio device                                                                 |
| `--loop`              | Repeat the replayed WAV. Only with `--replay`                                                                                                                                            |
| `record SECONDS`      | Ask the running process to record its audio to a 16-bit WAV beside its journal, wait until it is saved, then print its path. See [debugging.md](debugging.md)                            |
| `snapshot [JOURNAL]`  | Print the running process's open journal, with the entries it holds until what is playing is settled. With `JOURNAL`, print nothing and fail unless the open journal has that name       |
| `watch`               | Print the running process's live state as it changes, a line of JSON each. See [debugging.md](debugging.md)                                                                              |
| `renew NAME`          | Ask the running process to fill a cache again from its source: `collection`, `works` or `places`. See [Renewing a cache](#renewing-a-cache)                                              |
| `next-screen`         | Ask the running process to show the panel's next idle screen now, even at night, and print which it showed. Refused while a record is playing. See [eink.md](eink.md)                    |
| `set-screen NAME`     | Ask the running process to show the idle screen of the slot `NAME` now, even at night, and go on with the rotation from it. Refused while a record is playing. See [eink.md](eink.md)    |
| `queue-screen NAME`   | Ask the running process to show the idle screen of the slot `NAME` at the rotation's next move, in place of any queued before it, even while a record is playing. See [eink.md](eink.md) |
| `unqueue-screen`      | Ask the running process to drop the queued idle screen. See [eink.md](eink.md)                                                                                                           |
| `init`                | Write a starting `config.toml` and `.env` beside it, then print the command that runs the install                                                                                        |
| `service-unit`        | Print a [systemd](https://en.wikipedia.org/wiki/Systemd) unit for the install, filled in from where it is run. Fails when the config is missing                                          |
| `web`                 | Serve the web app to this machine's network until stopped. Exits with 78 where `[web]` is off or the `web` extra is missing. See [web.md](web.md)                                        |
| `web-unit`            | Print a systemd unit that serves the install's web app. Fails when the config is missing                                                                                                 |
| `durations-report`    | Print the observed track durations that are missing from or contradict Discogs. See [durations.md](durations.md)                                                                         |

`-c` and `-v` may come before or after a subcommand. Only a run and
`durations-report` take `-v`, and a run flag given with a subcommand is an
error.

A missing or wrong config ends every command but `init`, `service-unit` and
`web-unit` with one line that contains the reason, and with exit status 1 where
it is missing and 78 where it is wrong.

A replay runs the same process as a live run: it fetches the collection, calls
the identifier, posts to the webhook, refreshes the panel and writes the
history. Only the audio source differs, and a WAV that ends stops the process.
The journal is on the time base, so a replay's journal lines up with the live
run's.

## What a run does

1. Loads the config and opens the journal, when `[journal] enabled` is on.
2. Builds the identifier, before the fetch, so missing secrets fail the start in
   seconds.
3. Fetches the collection. On a cold cache this pages the whole Discogs
   collection, a request per release, and can take minutes.
4. Builds the event sinks (the webhook, the panel and the history) and the audio
   source.
5. Reports readiness and runs the loop: one block of audio every
   `[audio] block_ms`, measured, classified, and passed up through the
   turntable, which reads the audio as states such as idle and playing, to the
   album session, which tracks the record and track playing.

| Exit             | When                                                     |
| ---------------- | -------------------------------------------------------- |
| 0                | A requested stop                                         |
| 1                | The audio device stops delivering audio for five seconds |
| 78               | The config is wrong                                      |
| With a traceback | A crash                                                  |

## Signals

| Signal              | What happens                                                                                                                      |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `SIGINT`, `SIGTERM` | The process stops. The loop ends, the last events reach the webhook, the panel and the history, and the journal ends              |
| `SIGHUP`            | The collection is fetched again in full. Use it after editing a release on Discogs, because only a full fetch pulls edits through |

A stop is journaled with the signal that caused it. `Ctrl+C` in the foreground
sends `SIGINT`, and `systemctl stop` sends `SIGTERM`. Stopping takes some
seconds with an [e-ink](https://en.wikipedia.org/wiki/Electronic_paper) panel,
because the panel is blanked on the way out.

## As a service

`now-spinning service-unit` prints a systemd unit with the user, the absolute
path of the executable, the install directory and the config path filled in from
the install it is run from. The unit:

- **Waits for the network and a time sync** before starting, because every event
  is stamped with the wall clock and a Pi lacks a battery-backed clock.
- **Is a notify service.** The process reports readiness once the collection is
  fetched and the loop is about to start. Startup is allowed 60 seconds, and the
  process extends that deadline for as long as the fetch runs, so a large
  collection on a cold cache is not killed for taking long.
- **Has a 60-second [watchdog](https://en.wikipedia.org/wiki/Watchdog_timer).**
  The process pings systemd from the loop, after a block it measured, four times
  per deadline, so a ping proves the loop is turning. A loop that stops turning
  without exiting, such as a wedged driver call, is restarted.
- **Restarts always**, five seconds after an exit, with no limit on how often. A
  device left unplugged for a week must still come back when plugged in. Only a
  wrong config, which a restart would read again, leaves it stopped.
- **Caps memory at 512 MB** as a backstop.
- **Sets the working directory** to the install directory, because the
  [GPIO](https://en.wikipedia.org/wiki/General-purpose_input/output) library
  creates a file under a relative name, and without a writable directory the
  panel comes up disabled.

Secrets are read from `.env`, so the unit holds none. Follow the service's
output with `journalctl -u now-spinning -f`. Every line it shows is a
[journal](journal.md) entry.

## Renewing a cache

`now-spinning renew NAME` fills one cache again from its source, in the
background. What the cache holds stays in use until an answer replaces it.

| `NAME`       | What it does                                                    | Next one taken after |
| ------------ | --------------------------------------------------------------- | -------------------- |
| `collection` | Fetches every release from Discogs                              | 15 minutes           |
| `works`      | Learns every title and duration from MusicBrainz again          | 24 hours             |
| `places`     | Looks up again where each company that made a record is located | 1 hour               |

The wait counts from when the renewal began, and ends at most 15 minutes after a
failure. A restart clears it. A renewal of the works that failed continues from
where it stopped, unless the process restarts. `works` is refused where
`[musicbrainz]` is off, and `places` where neither `[eink]` nor `[facts]` is on.
Observed durations are measured from what is played, so nothing renews them.
`now-spinning watch` shows a renewal's progress.

## Appendix: in the code

- `now_spinning/__main__.py`: the entry point, the signal handlers, and the
  order things are built and torn down in
- `now_spinning/args.py`: the command line
- `now_spinning/live_state.py`: the live state `watch` prints
- `now_spinning/renewal.py`: the renewals, their cool-offs and their statuses
- `now_spinning/control.py`: the socket `renew`, `record`, `snapshot`,
  `next-screen`, `set-screen`, `queue-screen` and `unqueue-screen` reach the
  running process through
- `now_spinning/config.py`: the sections, their defaults and validators, and the
  rooting of relative paths at the config directory
- `now_spinning/install.py`: `init`, `service-unit` and `web-unit`
- `now_spinning/service.py`: readiness, the watchdog pings (four per deadline),
  the start-deadline extension, the `STOPPING=1` notification, and the
  unset-clock warning
- `now_spinning/process.py`: the loop and the stop request
- `now_spinning/audio/device.py` and `now_spinning/audio/wav.py`: the live and
  replayed sources, and the stall that exits with 1
- `now_spinning/audio/recorder.py`: the recording `record` asks for
- `now_spinning/templates/`: `config.toml`, `env` and the units
- `tests/test_args.py`, `tests/test_config.py`, `tests/test_install.py`,
  `tests/test_main.py`, `tests/test_service.py`
