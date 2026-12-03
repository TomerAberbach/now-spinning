# Now Spinning

A Python service for a Raspberry Pi that listens to a turntable, identifies what
record is playing against the user's Discogs collection, and tells a webhook, a
history file and an e-ink panel about it.

## Project structure

```
now-spinning
├── now_spinning/
│   ├── __main__.py           # CLI entry: load config, build each package, signals, exit order
│   ├── args.py               # The command line alone, separate so parsing is testable
│   ├── process.py            # The loop and composition root: build_signal, build_turntable,
│   │                         # build_album_session
│   ├── clock.py              # utc_now: the wall clock, read here alone
│   ├── live_state.py         # LiveState: what the process is doing now
│   ├── renewal.py            # Renewals: a cache filled again on request, and its cool-off
│   ├── progress.py           # Report: what long work tells how far it has gone
│   ├── idle_slot.py          # IdleSlot: the idle rotation's cycle of slots, apart from its screens
│   ├── place.py              # Place, and the distance from home
│   ├── units.py              # How a distance is written: miles or kilometers
│   ├── thread.py             # to_thread: blocking work on daemon threads; on_the_calling_thread
│   │                         # is the one override, for an example replay
│   ├── config.py             # pydantic-settings over config.toml + the .env beside it
│   ├── install.py            # `init` and the systemd unit, from templates/
│   ├── service.py            # sd_notify readiness, watchdog, start-deadline extension
│   ├── files.py              # write_json/read_json/CacheFile: the crash-safe JSON write
│   ├── http.py               # open_client: the one HTTP client every service is reached through
│   ├── control.py            # The Unix socket a running process takes `record`, `snapshot`,
│   │                         # `watch`, `renew`, `next-screen`, `set-screen` and the
│   │                         # queue's commands on
│   ├── generation.py         # SessionGeneration: what the session believes is playing, as a number
│   ├── offload.py            # Offloaded: one task stamped with the generation it left under
│   ├── suggest.py            # What to put on next, ranked; pure, so scripts/suggest.py runs it
│   ├── playback.py           # PlaybackEvent, NowPlayingSnapshot, EventOutlet: the vocabulary
│   │                         # analyze/ produces and notify/ consumes; imports nothing of ours
│   ├── templates/            # Starting config.toml (documents every setting), .env stub, unit
│   │
│   ├── audio/                # AudioSource ABC, device and WAV sources, in-band levels, clips
│   │   ├── pcm.py            # The samples' type, and how many frames a duration takes
│   │   ├── source.py         # AudioSource ABC
│   │   ├── device.py         # The sounddevice source
│   │   ├── wav.py            # The WAV file source, and the writer a recording goes through
│   │   ├── recorder.py       # A recording on request, beside its journal
│   │   ├── levels.py         # In-band (300 Hz – 5 kHz) RMS levels
│   │   ├── clips.py          # The PCM excerpt sent for identification
│   │   └── failed_clips.py   # The clips of failed attempts, kept to send again
│   │
│   ├── analyze/              # The three layers and their peers
│   │   ├── audio_signal.py   # Layer 1: the source measured, floored and classified
│   │   ├── turntable.py      # Layer 2: the states the audio signal moves through
│   │   ├── album_session.py  # Layer 3: the playing of one record
│   │   ├── identify_scheduler.py # When to ask the identifier; attempts and cancellations
│   │   ├── resolve.py        # Where identifications meet the collection
│   │   ├── acceptance.py     # Whether an answer stands
│   │   ├── playhead.py       # The tracked position within the side
│   │   ├── holds.py          # What is kept back until what follows resolves it
│   │   ├── duration_observer.py # Track spans becoming observed durations
│   │   ├── held_identification.py # An identification kept until the collection grows
│   │   └── playback_reporter.py # Transitions to playback events; the wall clock enters here
│   │
│   ├── identify/             # Identifier ABC + Identification
│   │   ├── identification.py # The ABC and what one call names
│   │   └── acrcloud.py       # The one implementation; no other code names ACRCloud
│   │
│   ├── collection/           # The releases the user owns, and everything asked of them
│   │   ├── source.py         # The source ABCs and AsPublished, apart so discogs/ and
│   │   │                     # musicbrainz/ import nothing of matching
│   │   ├── collection.py     # Collection ABC and InMemoryCollection
│   │   ├── live.py           # LiveCollection: the fetch layer, the overlay and the cache
│   │   ├── matching.py       # Find: a query against the releases, readings likeliest first
│   │   ├── release.py        # Release, Track and Company types
│   │   ├── titles.py         # Title normalization
│   │   ├── reader.py         # CollectionReader: the collection another process keeps
│   │   ├── cache.py          # The JSON caches kept between processes
│   │   ├── durations.py      # The observed-duration cache and overlay
│   │   ├── work.py           # What a collection holds about works
│   │   ├── works.py          # The work cache, learned from MusicBrainz
│   │   ├── places.py         # Looking up where a company is, and the cache of it
│   │   ├── geocode.py        # Resolving a company address to a place
│   │   ├── pacing.py         # The spacing of requests to a service that counts them
│   │   ├── discogs/          # The Discogs API alone, knowing nothing about matching
│   │   └── musicbrainz/      # The MusicBrainz API alone, knowing nothing about matching
│   │
│   ├── journal/              # The account of each album session, as JSONL
│   │   ├── entries.py        # One dataclass per entry kind
│   │   ├── writer.py         # The one file, and the only place a log line is emitted
│   │   ├── segments.py       # Which file the next entries go to
│   │   └── reader.py         # Reading a journal back
│   │
│   ├── example/              # The example format, the replay over one, and the truth export
│   ├── facts/                # What a side can end with, ranked; pure, like suggest.py
│   ├── stats/                # What the idle screens count, with none of their wording. Reads only
│   │                         # the history, releases, places and journal it is handed
│   ├── history/              # The listening history: a line per listen, a file per month;
│   │                         # lines.py writes and reads every line kind, and sides.py says
│   │                         # which side each listen was on
│   │
│   ├── web/                  # The web app's process, apart from the one that listens
│   │   ├── server.py         # uvicorn and its limits
│   │   ├── app.py            # The routes
│   │   ├── guard.py          # The checks on every request
│   │   ├── answers.py        # The shape of an answer and a refusal
│   │   ├── changes.py        # The changes, relayed to the listening process
│   │   ├── install.py        # The history and the collection, as they are now
│   │   ├── collection.py     # The collection and one release
│   │   ├── history.py        # The timeline
│   │   ├── origins.py        # Where a record was made, as far as its places are known
│   │   ├── stats.py          # The numbers behind the stats pages
│   │   ├── pages.py          # The frontend's page, its policy and its files
│   │   ├── static/           # The frontend as built. Gitignored
│   │   ├── suggestions.py    # What to put on next, chosen by tag, hour or duration
│   │   ├── panel.py          # The panel's picture and previews
│   │   ├── previews.py       # The idle screens drawn for a preview
│   │   ├── relay.py          # Waiting on the listening process
│   │   └── live.py           # The one watch of the listening process, shared by every client
│   │
│   └── notify/               # Where playback events go
│       ├── sinks.py          # EventSink ABC + EventDispatcher
│       ├── webhook.py        # The webhook sink
│       ├── live.py           # The live state's sink, always on
│       ├── history.py        # The history sink
│       ├── endings.py        # Enrich an ending with a fact or a suggestion
│       ├── fact_finder.py    # Picks the fact for a side ending
│       ├── suggester.py      # Picks the suggestion for a record ending
│       └── eink/             # The Waveshare panel sink
│           ├── sink.py       # EinkSink: the event sink, its task and its schedule
│           ├── screen.py     # What should be shown: card, status, blank, held, idle
│           ├── idle.py       # The idle rotation: its screens' data, the night
│           ├── render.py     # Screen to frame, through screens/
│           ├── cities.py     # A city as far from home, from cities.json (GeoNames)
│           ├── land.py       # The world's land and borders, from land.json (Natural Earth)
│           ├── schedule.py   # When to refresh, and how
│           ├── panel.py      # The hardware: waveform and register reasons in its comments
│           ├── selftest.py   # `python -m now_spinning.notify.eink`: drive the panel by hand
│           ├── screens/      # Each screen drawn: what it shows and where
│           │   ├── card.py       # The now-playing screen
│           │   ├── status.py     # The status screen
│           │   ├── scale.py      # The text and icon sizes the screens share
│           │   ├── heading.py    # The heading and subheading the idle screens open with
│           │   ├── listening.py  # A year of listening as a grid of cells
│           │   ├── distance.py   # The groove traced, under the record icon
│           │   ├── trace.py      # The last record's tracks as stacked level lines
│           │   ├── clock.py      # A clock face of the hours listened in
│           │   ├── decades.py    # The time listened, by the decade the music came out
│           │   ├── connections.py # The credits records share, as arcs
│           │   ├── collection.py # Every record in the collection, shaded by its plays
│           │   ├── genres.py     # The genres listened to week by week, as a streamgraph
│           │   ├── most_played.py # The records played most in the last 30 days, ranked
│           │   └── origins.py    # Where the record played last was made, on a map
│           └── draw/         # What the screens are drawn with, below the screens
│               ├── typeset.py    # Shaped type through Raqm; pins fribidi
│               ├── text.py       # Type centered, placed by its ink, or on a label
│               ├── sheets.py     # Grays dithered, and fine lines supersampled
│               ├── dither.py     # Grays the panel cannot drive, made of the ones it can
│               ├── cells.py      # The shaded cells and the legend the grids share
│               ├── icons.py      # The record and sleeve icons
│               ├── fonts/        # The typefaces, with their licenses
│               └── images/       # The icon sources, with attribution
│
├── tests/                    # Mirrors now_spinning/, one test_*.py per module
│   ├── conftest.py           # Restores the journal
│   ├── fakes.py              # The stubs an album session is built from
│   ├── goldens.py            # Compares renders to committed PNGs
│   ├── paths.py              # REPO_ROOT and EXAMPLES
│   ├── scripts/              # Runs the offline scripts over a made-up install
│   └── test_examples.py      # Replays every example and checks its expected.json
│
├── examples/                 # Real album sessions as journals + truth (see examples/readme.md)
│   ├── <name>/               # data.jsonl, expected.json and eink/ goldens
│   └── screens/              # Edge-case screens no session produces
│
├── web/                      # The frontend: React Router (SPA mode), Tailwind, React Aria
│   ├── app/api/answers.ts    # Generated by scripts/web-types
│   ├── app/live/             # The one live stream every page reads
│   ├── app/stats/            # The charts; geometry.ts and map.ts are pure and tested
│   └── e2e/                  # Playwright over the real web process and a made-up install
│
├── scripts/
│   ├── check-web             # Every CI gate of the frontend
│   ├── build-web             # Build the frontend into now_spinning/web/static
│   ├── web-types             # Generate the frontend's types from the web app's answers
│   ├── check                 # Every CI gate below, reporting each failure
│   ├── format                # ruff + mdformat; the CI gate
│   ├── lint                  # The CI gate
│   ├── typecheck             # basedpyright strict; the CI gate
│   ├── test                  # pytest, finding fribidi first; the CI gate
│   ├── journal               # The newest journal on the Pi, as a timeline
│   ├── read_journal.py       # Print a journal as a timeline
│   ├── resend_clips.py       # Send saved clips to the identifier again, varied
│   ├── refind.py             # Re-run the find over a journal's recorded answers
│   ├── export_example.py     # Turn a journal into an example
│   ├── suggest.py            # What to put on next, offline
│   ├── facts.py              # What each side would end with, and how often
│   ├── credit_roles.py       # Copy Discogs's credits list into facts/roles.json
│   ├── cities.py             # Copy GeoNames's cities into notify/eink/cities.json
│   ├── land.py               # Copy Natural Earth's land into notify/eink/land.json
│   ├── install_args.py       # The install arguments the offline scripts share
│   ├── discogs               # What the API serves for a release
│   ├── pi-env                # Where the Pi is
│   ├── pi-setup              # Prepare a Pi
│   ├── record-on-pi          # Record the Pi's audio, then copy it and its journal here
│   ├── replay-on-pi          # Replay a recording on the Pi, apart from the live install
│   ├── sync-to-pi            # Copy the checkout over
│   └── deploy-to-pi          # Sync + restart + verify (refuses mid-record)
│
├── typings/                  # Stubs for sounddevice and epaper
├── docs/                     # For users, not contributors
│   ├── setup.md              # Blank SD card to running service
│   ├── usage.md              # Operating it, and troubleshooting
│   ├── data.md               # The webhook's payload and the history's lines
│   └── how-it-works.md       # A short overview for the curious
├── .claude/
│   ├── skills/               # audit-journal, export-example and audit-recording
│   └── hooks/lint-format.sh  # Lints and formats each written file
├── glossary.md
└── readme.md
```

## Development

Everything runs through `uv`:

```sh
uv sync                                         # Runtime + dev deps

# Everything CI runs. Run before handing work back
scripts/check

# The CI gates. CI runs these same scripts, so a local pass is the CI pass
scripts/format [--check]                        # ruff + mdformat; takes --check alone
scripts/lint [--fix]
scripts/typecheck
scripts/test tests/analyze/test_turntable.py    # One test file (prefer this to the suite)
UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py tests/notify/eink/test_eink_screens.py

scripts/check-web                               # The frontend's CI gates, which need Node
scripts/build-web                               # Build the frontend into the package
scripts/web-types                               # After changing what a route answers
cd web && pnpm dev                              # Beside a `now-spinning web`

# Run the service
uv run now-spinning init                        # Write config.toml and .env here
uv run now-spinning                             # Run over the audio device
uv run now-spinning --replay side-a.wav -v      # WAV replay (--loop to repeat)
uv run now-spinning record 600                  # Ask the running process for a recording
uv run now-spinning snapshot [<journal>]        # Its open journal, held entries included
uv run now-spinning next-screen                 # Show the panel's next idle screen now
uv run now-spinning set-screen origins          # Show one idle screen now
uv run now-spinning queue-screen origins        # Show it at the rotation's next move
uv run now-spinning web                         # Serve the web app, where [web] is on
uv run now-spinning renew works                 # Fill a cache again from its source
uv run now-spinning -c other/config.toml        # An install in another directory
uv run now-spinning durations-report            # Observed vs Discogs durations

# Read what happened
scripts/journal [--list]                        # The newest journal on the Pi, as a timeline
uv run python scripts/refind.py <journal.jsonl> # Re-run the find over its recorded answers
uv run python scripts/resend_clips.py <clip>    # Identify a saved clip again, varied
scripts/discogs <release-id>                    # What the API serves for a release

# Offline analyses
uv run python scripts/suggest.py --after <release-id>
uv run python scripts/facts.py --rates          # What each side would end with, and how often

# The Pi
scripts/deploy-to-pi                            # Sync + restart + verify (refuses mid-record)
scripts/record-on-pi 600                        # Record, then copy the WAV and journal here
scripts/replay-on-pi recordings/<name>.wav      # Replay it on the Pi with real identify calls
```

`basedpyright` runs strict over `now_spinning`, `tests` and `scripts`, so
`reportPrivateUsage` applies to tests too.

## Testing

- Uses `pytest`. `tests/` mirrors `now_spinning/`, one `test_*.py` per module,
  and `tests/fakes.py` holds the stubs an album session is built from
- A test reaches only what a caller outside the package may reach. Drive through
  the public step (`Process.step`, `AlbumSession.step`, `EinkSink.step`), assert
  through the test double, shorten a duration as a setting on the object rather
  than a patched constant, or extract the decision stateless and public.
  Reaching a private name says the interface is missing something
- An example is a journal plus `truth.*` entries, and the replay ignores the
  config on its `process.started`, so a threshold change shows up as an
  `expected.json` diff. Re-exporting overwrites a reviewed start only with a
  fingerprint's
- Run the e-ink goldens through `scripts/test`, never bare `pytest`. Type is
  shaped, and shaping requires fribidi (`typeset.py` pins `RAQM`); without it
  the goldens error out. macOS strips `DYLD_*` from protected interpreters, so
  `scripts/test` finds and exports the library path itself (`FRIBIDI_LIB_DIR`
  overrides the search). Don't restore a `DYLD_*` export in CI or a wrapper: it
  is dropped at the next shebang and looks exactly like fribidi being absent

## Glossary

@glossary.md

## Principles

### Docs

- `docs/` holds what a user needs to operate Now Spinning, and one overview of
  how it works. Keep thresholds, rules and code names out of it. They belong in
  the code and its comments
- Update `docs/data.md` when a webhook or history field changes, and
  `docs/usage.md` when a command or an idle screen does

### Config and install

- Secrets are stored in `.env` only. `config.toml` holds the rest. Both are
  gitignored, and `now-spinning init` writes them from `templates/`. A file the
  user needs a copy of ships in `templates/`, because an install from PyPI has
  no checkout
- The config file's directory is the whole of the install. Every relative path
  setting is resolved against it, and the secrets are read from the `.env`
  beside it. Root a new path setting the same way (`config.py`'s
  `_root_paths_at`). Nothing of ours reads the working directory. The unit still
  sets `WorkingDirectory` for `lgpio`, which writes a FIFO under a relative name
- Only a section's `enabled` turns an optional feature off, and it defaults off.
  A disabled feature is absent, never present and silent:
  `notify.build_dispatcher` builds no sink for a section that is off, so nothing
  downstream holds an `if disabled` branch. `templates/config.toml` is the
  recommendation of what to turn on rather than a copy of the defaults.
  `[journal] levels` is the exception: it defaults on, and turning it off drops
  the level trace from the journal
- The journal is optional, and `[journal] enabled` defaults off like every
  feature. `templates/config.toml` turns it on because a recording and
  `snapshot` need journal files. Ask the running process for a recording
  (`scripts/record-on-pi`) when the audio is needed. Audio is needed only to
  change the layer below the journal. A recording is a journal feature: it is
  named after the open journal, renamed and pruned with it, and refused while no
  journal files are written
- A published release names no dependency by URL. PyPI rejects it, so the `eink`
  extra takes `waveshare-epaper`, pinned: diff its `epd13in3k.py` and
  `epdconfig.py` against Waveshare's repo before moving the pin. Its declared
  `RPi.GPIO` is dropped in three places that must move together:
  `[[tool.uv.dependency-metadata]]`, and the `sys_platform == 'never'` override
  in `scripts/pi-setup` and in CI's Package job
- Targets Python ≥3.11 (`StrEnum`, `datetime.UTC`, `tomllib`). `basedpyright`
  checks against 3.12 for numpy's stubs; ruff and CI's 3.11 job enforce the
  floor

### The Pi

- Read a journal with `scripts/journal`, check a change to the find with
  `scripts/refind.py`, and put a change on the Pi with `scripts/deploy-to-pi`.
  The service runs from a `uv tool` install that picks a sync up only while it
  is editable, which deploy verifies, and it refuses while a record plays
  because a restart cuts the journal short
- A JSON cache is written through `files.write_json`, never `Path.write_text`:
  the Pi loses power when its plug is pulled. Any new state kept across restarts
  goes out the same way
- Hardware imports are lazy (`sounddevice`, the panel drivers), inside the
  functions that use them, so tests and replay run without hardware

### Journal and history

- Everything logged is journaled, except that a journal file cannot be written.
  Only `journal/writer.py` emits log lines: to log, add an entry type in
  `journal/entries.py` and `journal.write(...)` it. `-v` filters the terminal
  alone, never the files. `[journal] enabled` is about the files alone, so a
  feature must never journal to get a log line, nor stay quiet because files are
  off. A message is one line,
  `Statement[; consequence] [(key=value, key=value)]`, and
  `tests/journal/test_journal.py` checks it. Use sentence case with no trailing
  period, and put numbers, thresholds and flags in the trailing group under
  snake case keys. Write a release as `Artist — "Title"` and a track as
  `A1 "Title"`, levels in `dBFS`, and durations in `s` or `ms`
- Where the journal files divide arrives through `journal.*` (`playback_began`,
  `identified`, `unidentified`, `playback_ended`), the same ambient way as
  `journal.write`. Keep `hold`/`commit`/`rotate`/`rename` off that surface: they
  are the mechanics `segments.py` drives, and a caller reaching them places
  entries behind the segmenter's back. Use `journal.write_once` for an entry
  written once per journal, because only the journal knows when a file rotated
- A history line records what happened, never a verdict on it. A new field is
  additive and `v` moves only when an existing one changes meaning
- Only `HistorySink` (`notify/history.py`) writes the history directory, on its
  one worker. It writes the fact and suggestion lines from the enriched ending.
  `FactFinder` and `Suggester` read the history they are handed and write
  nothing

### Concurrency and time

- The program is one asyncio loop, and blocking work goes through
  `thread.to_thread`, never `asyncio.to_thread`. asyncio's executor joins its
  workers at interpreter exit, so a hung panel refresh or fsync would keep the
  service from restarting. `thread` runs each job on its own daemon thread and
  leaves a hung one behind, and `__main__` then skips the exit handlers, which
  can wait on the same call. Never patch `to_thread` per module: an example
  replay redirects every module through `thread.on_the_calling_thread()`, and
  one module missed makes it silently stop reproducing
- No layer reads the clock. `now` is always a parameter. The examples replay on
  a virtual clock injected at `Process.step`, so a `time.monotonic()` inside a
  layer produces plausible, wrong example output rather than failing. The wall
  clock enters the playback events at `analyze/playback_reporter.py` alone,
  where sink vocabulary begins, and `FactFinder` and `Suggester` take the
  instant rather than reading one. `HistorySink` reads the wall clock to stamp
  the shutdown, which no event carries, and `EinkSink` reads it for the idle
  rotation's night and screens and for when the panel painted. Outside the
  layers, `LiveCollection`'s fetch schedule reads `time.monotonic()`, and the
  clocks of `Pacer` and `Renewals` default to it. `Renewals` also reads the wall
  clock, to state when the next is taken. An example replay builds none of them
- Facts and suggestions read an instant's local time through a `zone`, by the
  offset in force at that instant, where `None` means the system's rules. Never
  capture one offset and apply it to every instant. Tests pass a `zone`, so none
  depends on the system's
- Offloaded work follows staleness rules, because the album session moves while
  it runs: the coroutine closes over copies, anything compared against previous
  state is read at apply, anything anchored in time uses `captured_at` rather
  than the return moment, and the session generation is re-checked at apply
  (`offload.py` journals `offload.stale`). The seed is anchored to `captured_at`
  in particular: anchoring to the reply slides every track start by the round
  trip and corrupts every observed duration silently
- A scoped lifetime is entered, not started (`__aenter__`/`__aexit__` on
  `__main__`'s `AsyncExitStack`), so construction stays loop-free and a test can
  build one with no loop running. `request_additions()` answers the generation
  to wait past, or `None` when nothing will come of it

### The web app

- The web process writes nothing and looks nothing up. It reads the install's
  files, and a change goes to the listening process as a fixed control command.
  Never relay a client's bytes to the socket, which also takes `record` and
  `snapshot`. Never import `web/` from outside it but in `__main__`, because the
  `web` extra is optional
- Every answer passes through `web/guard.py`. A change is a `POST`, and a `GET`
  changes nothing
- A change to what a route answers changes `web/app/api/answers.ts`: run
  `scripts/web-types`, and add a new answer to `scripts/web_types.py`
- The frontend has no inline style or script of its own, and loads nothing from
  another origin but covers. Its theme has only the panel's grays and one
  accent, with Tailwind's other colors cleared. Never write "the Pi" in its text

### Interfaces

- An interface is an ABC, and an implementation says which one it implements. No
  `Protocol` unless the thing cannot be subclassed. Defaults live on the base.
  Where a base class would put the import in the wrong direction, it moves to
  its own module: `collection/source.py` holds the source ABCs, so `discogs/`
  and `musicbrainz/` implement them without importing matching
- Every HTTP call is ours, over `httpx2`, pinned because it releases fast. No
  service SDK. Each service's rate limit is ours to respect

### Audio

- Levels are measured in-band (`audio/levels.py`, 300 Hz – 5 kHz). Every
  `[turntable]` level bound and every example level trace is in that domain,
  20–30 dB below broadband. Don't mix the two

### Analysis layers

- The analysis is three layers, and each reaches only its neighbour
  (`analyze/`). Each drives the one below and reads only its public API; a layer
  may forward a lower capability through its own API (`clip()`, `flush()`) but
  never the lower object. `clip()` is the only forward that passes data, and
  adding a second is a design decision. The audio source is a scoped lifetime
  that `Process` enters, so no layer opens or closes it. What the layer below
  cannot determine (`SideExpectation`, what the floor may adopt from this block)
  is passed down as a parameter, never returned up. The composition root builds
  the layers so a test can hand any piece in already made
  (`tests.fakes.ScriptedTurntable`). `AudioSignal.classify` stays one call
  because the floor must take the level before that level is classified

### Identifying

- Identification is a peer, not a layer, and it is submit/apply, never inline:
  the clip goes out in one step and the answer is applied in a later one.
  `identify/` names `collection/` nowhere; the caller supplies `resolve`. What
  the album session does to the scheduler is one call per intent (`interrupt`,
  `abandon`, `aclose`)
- Identify once per track, then track locally. The playhead advances from the
  tracklist between identifications; a resume in the ambiguous band asks the
  identifier to arbitrate, and an overrun triggers one re-identify per track.
  Don't add per-block or periodic re-identification. The late attempts are only
  for a track given up on with nothing tracked
- Weak acceptance is accepted only onto the tracked track or the next one
  (`analyze/acceptance.py`). Owning the record confirms the release, not the
  track. Keep the constraint on weak acceptance only
- A find answers every reading an identification could be, one per release, and
  the playhead narrows them. Above the playhead nothing learns a record was in
  doubt except `at_end_of_side` and `on_last_side`, which answer only where
  every reading agrees. `settled` says whether anything may be written down
  against the reading
- A seeded or learned duration arms the timing model and proves nothing
  (`playhead.DurationSource`): it never advances the playhead locally, and a
  medley is never seeded (`Reading.medley_part`)

### Collection

- The overlay and the cache are ordered on purpose in `collection/live.py`. The
  observed-duration overlay is inside matching because `_break_tie` ranks on
  duration; it is rebuilt only when `generation` moves, never on an observation;
  and what is written back to the collection cache is the fetched view
  (`AsPublished`), never the overlaid one. Nothing outside an implementation
  replaces `releases`. A fetch that changes membership and a learn pass that
  learned something move `generation`. An example replay builds no fetch layer
- Only vinyl is fetched (`discogs/documents.py`'s `formats_are_vinyl`), and the
  full fetch stays on the TTL because only it pulls metadata edits through.
  `SIGHUP` forces one

### Notifying

- Event sinks are the plugin point (`notify/sinks.py`): implement `EventSink`,
  join the list in `notify.build_dispatcher`. `handle()` must not block the
  loop; slow I/O runs on a task or thread the sink owns. The dispatcher hands
  over one event and nothing about the ones before it
- A held event is stamped where it happens (`StampedTransition`). Don't add a
  back-dating parameter to `emit`; put the answer on the transition
- A fact says what the sleeve and the last twenty minutes could not. The words
  *never*, *ever*, *first* and *yet* are banned, every count names its window,
  and a fact states a measurement rather than a verdict. It fits two wrapped
  lines on the panel, with at most one number. `rarity` is declared per shape
  from `scripts/facts.py --rates`, so re-run it when the catalog or the
  collection changes

### E-ink

- E-ink physics are stated in the types. A `Strip` is full-width, bilevel, ink
  that only grows, and rotation is a `RotatedPanel` around the panel. Don't let
  a midtone into the strip, don't narrow the post-gray resync back to the strip,
  and keep every panel entry point going through `_wake_bus` first; `panel.py`'s
  comments hold the waveform and register reasons
