# The service

```
now_spinning
├── process.py      # The loop, and the composition root that builds the layers
├── playback.py     # The vocabulary analyze/ produces and notify/ consumes
├── control.py      # The Unix socket a running process takes commands on
├── live_state.py   # What the process is doing now, for `watch` and the web app
├── renewal.py      # A cache filled again on request, and its cool-off
├── backup.py       # What `backup` writes and `restore` puts back
├── offload.py      # A task whose result is dropped once what is playing changes
├── templates/      # What `now-spinning init` writes
├── audio/          # The audio source, its levels, and the clips cut from it
├── analyze/        # Turns audio into what is playing
├── identify/       # The service asked what a clip is
├── collection/     # The releases the user owns
├── journal/        # The log of each album session
├── history/        # The permanent record of what was listened to
├── facts/          # What to say about a record when a side ends
├── stats/          # What the idle screens and the web app's stats count
├── notify/         # Where playback events go
├── example/        # The example format, and the replay over one
└── web/            # The web app's process
```

## Config

- Only a section's `enabled` turns an optional feature off, and it defaults off.
  Build nothing for a feature that is off, so no code downstream checks for it
- Never read the working directory. Type a path setting as `Path`, and the
  config resolves it against its own directory
- Put a file the user needs a copy of in `templates/`, because an install from
  PyPI has no checkout

## Logging and files

- To log, add an entry type in `journal/entries.py` and `journal.write(...)` it.
  Only `journal/writer.py` emits log lines. `[journal] enabled` controls the
  files alone, so write entries whether it is on or off
- Write state kept across restarts through `files.py`, never `Path.write_text`.
  The Pi loses power when its plug is pulled
- Add a file that can't be fetched again to `backup.py`, unless it holds keys

## Concurrency and time

- Run blocking work through `thread.to_thread`, never `asyncio.to_thread`.
  asyncio joins its threads at exit, so a hung panel refresh would keep the
  service from restarting. Never patch `to_thread` in one module, because an
  example replay redirects them all through `thread.on_the_calling_thread()`
- Take `now` as a parameter in the analysis layers, facts, and suggestions
  instead of reading a clock. Examples replay on a virtual clock, so reading the
  real one produces plausible, wrong output rather than an error
- Convert an instant to local time through a `zone`, where `None` means the
  system's rules. Never apply one captured offset to every instant, because
  daylight saving changes it

## Interfaces

- Write an interface as an ABC. Use a `Protocol` only for a thing that can't be
  subclassed
- Call services over HTTP through `http.py`, with no service SDK, and respect
  each one's rate limit
- Import hardware libraries inside the functions that use them, so tests and
  replays run without hardware

## Levels

Every level is measured over 300 Hz – 5 kHz, so it is 20–30 dB below a broadband
measurement of the same sound. Never compare the two.
