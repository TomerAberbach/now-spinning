# Record Keeper

Turns a vinyl listening session into structured now-playing webhook events:
capture audio (line-level USB interface) → detect playback state → identify via ACRCloud →
resolve against the Discogs collection → POST JSON on every state transition.

## Commands

Everything runs through `uv` (the project's env/dependency manager):

```bash
uv sync                                # install runtime + dev deps (incl. dev group)
uv run record-keeper -c config.toml    # live capture
uv run record-keeper -c config.toml --file side-a.wav -v   # offline WAV replay
uv run record-keeper -c config.toml --record side-a.wav    # live capture, also saved to WAV
uv run record-keeper -c config.toml --durations-report     # observed vs Discogs durations
uv run pytest tests/state/test_machine.py    # run a single test file (prefer this)
UPDATE_SNAPSHOTS=1 uv run pytest tests/notify/eink/test_eink_snapshots.py tests/notify/eink/test_eink_screens.py  # regenerate e-ink goldens
uv run ruff format --check .           # formatting check (CI gate)
uv run ruff check .                    # lint (CI gate)
```

`ruff` does both formatting and linting; no black/flake8/isort.

## Layout

```
record_keeper/
  __main__.py        # CLI entry: parse args, load config, wire components, signals
  orchestrator.py    # the analysis/decision loop tying every subsystem together
  offload.py         # DaemonExecutor + to_thread: blocking work, off the loop
  config.py          # pydantic-settings: config.toml + .env, validated at startup
  models.py          # State enum + Release/Track/Identification/NowPlaying/Transition
  service.py         # sd_notify readiness + watchdog pings (no-op outside systemd)
  audio/             # capture (ring buffer), levels (in-band dBFS + noise floor), sampler,
                     # source_file.py (WAV replay), recorder.py (--record: live capture to WAV)
  identify/          # acrcloud.py: HMAC-signed multipart identify request (no SDK)
  catalog/           # discogs.py (fetch/cache/fuzzy-match) + tracklist.py (parse positions/durations)
                     # + durations.py (observed-duration cache, overlay, mismatch report)
                     # + refresh.py (background re-fetch: full on the cache TTL,
                     #   targeted when an unknown record asks)
                     # + cachefile.py (write_json: the caches' crash-safe write)
  journal/           # the session journal (see docs/journal.md): records.py (one
                     # frozen dataclass per kind, each with its log level and
                     # its terminal rendering) + writer.py (JSONL + logger,
                     # hold/rotate/prune) + segments.py (one file per record
                     # played: the split rule and the naming)
                     # + reader.py + fixture.py (examples/, in the same format:
                     # journal records plus the truth.* a journal can't hold)
  state/             # machine.py (transition rules) + tracker.py (local playhead)
  notify/            # events.py (Event + EventSink protocol + dispatcher)
                     # + webhook.py (webhook sink: payload build + retry/backoff POST queue)
  notify/eink/       # optional Waveshare e-ink now-playing display sink; bundles
                     # fonts/ + images/. screen.py (event -> Card/Status/Blank/Held,
                     # the one place now_playing's dict is read),
                     # sink.py (the EventSink: refresh policy,
                     # worker task, partial vs full), render.py (screen -> frame,
                     # quantized to 4 gray levels; progress band flattened to bilevel),
                     # playing.py + status.py (the two kinds of screen),
                     # typeset.py (type/spacing scale, measuring, wrapping, fitting),
                     # icons.py, display.py (the panel), selftest.py (python -m ...)
tests/               # a package mirroring record_keeper's layout, one test_*.py
                     # per module; no hardware or network needed. Shared helpers
                     # sit at the root and import as `tests.<name>`: replay.py
                     # drives the real Orchestrator.step over an example, stubbing
                     # only the edges (clock, rms_dbfs, source, ACR, fetch, to_thread);
                     # goldens.py compares rendered screens to committed PNGs;
                     # paths.py locates examples/
examples/            # real-session fixtures in journal format (see examples/readme.md);
                     # created from session journals via scripts/export_example.py;
                     # <album>/eink/ holds golden e-ink renders (image snapshot tests),
                     # screens/ the edge-case screens no session produces
scripts/             # setup helpers (sync-to-pi, pi-setup, pi-install-service)
                     # + export_example.py
systemd/             # record-keeper.service unit for the Pi (runs via `uv run`)
.github/workflows/   # ci.yml: format, lint, full pytest on 3.11-3.13 x ubuntu/macOS
                     # (macOS installs fribidi and points DYLD at it, or the
                     # e-ink goldens refuse to run)
docs/                # everything readme.md's "Docs" section links out to:
                     # hardware.md (the parts, the wiring, the panel and its
                     # care — what a thing must be, not what to run),
                     # setup.md (blank SD card to running service, debugging a
                     # past session — the steps, in order), state-machine.md
                     # (Mermaid diagrams of states, transition rules, ACR flow),
                     # webhook.md (the payload, its fields, delivery),
                     # journal.md (the session journal: format, record kinds,
                     # message style)
config.example.toml  # copy to config.toml (gitignored); non-secret settings.
                     # Every setting is documented here, in place; the readme
                     # doesn't repeat them
.env.example         # copy to .env (gitignored); secrets only
```

## Conventions & constraints

- **Secrets live in `.env` only** (`ACR_*`, `DISCOGS_TOKEN`); `config.toml` holds
  non-secret settings. Both are gitignored; copy from the `*.example` files.
- **Nothing is logged that isn't journaled** (`journal/`, and docs/journal.md).
  Every run appends JSONL records on the audio's own time base, and each
  terminal line is one record's `message()`. So nothing emits a log line
  outside `journal/writer.py` (`__main__` configures the root logger and
  `records.py` names each record's level; neither logs): to say something, add
  a record type in `journal/records.py` and
  `journal.write(...)` it. Three rules follow. The journal is **never filtered
  by log level** — `-v` decides only what reaches the terminal, while a
  production session still journals every debug-level decision, which is the
  entire point. **`[journal] enabled` is about the files alone**: a record
  renders to the terminal whether or not one is open (`Journal.write` logs
  first and appends only `if self._file is not None`), so a feature must never
  journal a record *because* it wants a log line, nor stay quiet on the
  grounds that files are off. And messages follow one shape,
  `Statement[; consequence] [(key=value, ...)]`: sentence case, no trailing
  period, numbers and flags only in the trailing group, `Artist — "Title"` for
  a release and `A1 "Title"` for a track. `tests/journal/test_journal.py` holds the
  style to it.
- **Every optional feature is switched by its section's `enabled`, and all of
  them default off.** Nothing else turns a section off: a setting left unset
  is a default, never a disabled feature, which is why an enabled `[webhook]`
  is required to carry a `url` rather than treating a missing one as off. A
  disabled feature is **absent, not present and silent**: `__main__` builds
  neither `WebhookSink` nor `EinkSink` unless its section is on, so nothing
  downstream carries an `if disabled` branch and a session says nothing at all
  about a feature nobody asked for.
  Defaulting off keeps a feature from running on settings nobody wrote down,
  and makes `config.example.toml` the recommendation of what to turn on rather
  than a copy of the defaults — `pi-setup.sh` copies it, so a fresh Pi still
  comes up with the journal, webhook, and display on. Options *within* a
  section keep their own idiom: a bool of their own (`grayscale`, `levels`) or
  a zero that means off (`progress_refresh_s`).
- **A journal is cheap next to a WAV; recording is the opt-in one.** A record's
  journal is ~500 KB against the ~400 MB of its audio, so `[journal] enabled`
  is worth leaving on for any session (`keep_sessions` bounds the directory)
  while `--record` stays per-run. Audio is needed only to change the layer
  *below* the journal —
  how levels are measured, or what clip goes to ACR; everything downstream of
  levels and ACR responses the journal covers alone.
- **One journal per record played, not per run** (`journal/segments.py`): the
  service runs for months, so a journal per process is a file that only grows
  past a gigabyte a year, and `keep_sessions` never gets to bound a directory
  holding one file. The boundary is idle but cannot be *drawn* there — side B
  after side A crosses idle exactly like a different record going on, and only
  what plays next tells them apart. So a needle drop **holds** the journal and
  the identification settles where the held records land: the open file for
  the next side, the same side again, or an onset that never became music; a
  new one for a different record, a side out of order, or a side nothing could
  identify. A hold outlasting the identify budget settles as unidentified, so
  a crash loses at most that. `t` keeps one epoch across every file of a run
  (a record's own `clip_start_t` must stay comparable with the `t` beside it),
  while `seq` restarts per file. Files lead with their timestamp so `prune`
  can still sort them chronologically, and it deletes unnamed journals first —
  a restart loop leaves one per boot and would otherwise evict every named
  journal in minutes.
- **Idle is traced coarsely** (`orchestrator._level_shape`): the level trace
  is most of a journal's bulk, and a turntable is idle almost all the time —
  per-block idle costs ~12 MB a day to say the room was quiet. Each journaled
  idle level is the *loudest* block of an `idle_level_s` window, since the
  trace exists to show what crossed a threshold and a mean would bury the
  needle drop that failed to register, which is the only thing anyone reads an
  idle trace for. `Levels.block_ms` carries the resolution the record was
  written at, so a `levels` record is no longer uniformly per-block: anything
  reading a trace (`fixture.load`, `export_example.level_trace`) must lay each
  record out at its own stride.
- **The program is one asyncio loop, and blocking work goes to a thread**
  (`offload.py`). Three things cannot be coroutines and are the reason the
  executor exists: PortAudio's callback is a foreign C thread, the e-ink panel
  is seconds of blocking SPI, and `discogs_client` is synchronous. Reach them
  with `offload.to_thread`, never `asyncio.to_thread` — the executor matters.
  Both a `ThreadPoolExecutor` and asyncio's default one join their workers at
  interpreter exit, so the process cannot go down until the last job comes
  back, while `DaemonExecutor`'s one-daemon-thread-per-job leaves a hung job
  behind. An appliance the service manager is restarting has to be able to do
  that. Homogeneity is at the orchestration layer only; underneath, blocking
  work is still blocking — asyncio just stops the loop waiting on it.
- **Offloaded work follows four staleness rules**, because the session moves
  while it runs. (1) The coroutine closes over copies — the clip, the attempt,
  the capture time — and never reads mutable orchestrator state. (2) Anything
  compared against what we believed before is read fresh at apply, which is
  why `context_before` is read there and not at submit. (3) Anything the
  result anchors in time uses `captured_at`, never the moment it returned;
  this is the one that corrupts data silently rather than failing (see the
  identify bullet). (4) A loop-side guard is re-checked at apply — the
  `epoch` counter, bumped on tracker reset, on the transition to `IDLE`, and
  on each accepted seed — and a mismatch drops the result and journals
  `work.stale`.
- **Event sinks are the plugin point** (`notify/events.py`): anything reacting
  to playback events — the log, the webhook, a now-playing display — implements
  the `EventSink` protocol and joins the `EventDispatcher` list in
  `__main__.py`. `start`, `stop` and `handle` are all coroutines awaited on the
  analysis loop, so `handle()` must not block it; slow I/O belongs on a task or
  thread the sink owns (see `WebhookSink`). The dispatcher isolates sink
  failures and chains each event to its predecessor.
- **`sounddevice` and `discogs_client` are imported lazily** inside the functions
  that use them, not at module top, so the test suite and the file-replay path
  run without PortAudio/hardware or network. Keep new hardware/network imports
  lazy too. `discogs_client` is also why `requests` is still a dependency —
  nothing here imports it; everything of ours posts with `httpx2`, pinned
  rather than floored because it is young and releasing fast.
- **`audio.capture.AudioSource` is a Protocol**; `DeviceCapture` (live) and
  `FileSource` (WAV replay) are interchangeable. Anything reading audio should
  depend on the protocol, not a concrete source.
- **Levels are measured in-band, not broadband** (`audio/levels.py`
  `band_rms_dbfs`, 300 Hz – 5 kHz). Rumble and warp sit below that band and
  are often louder than the music, so broadband a quiet passage and a silent
  groove read alike — the failure that made a symphonic record flap between
  `playing` and `silence` every few seconds. In-band, gaps and run-out land on
  a groove floor near −83 dBFS across every measured record while the quietest
  playing stays above −60. Every `[state]` threshold lives in this domain and
  is 20–30 dB below its broadband equivalent; don't mix the two, and note that
  `examples/*/data.jsonl` level traces are in-band too.
- **State machine timing vs. timestamps:** `StateMachine.step` takes a *monotonic*
  `now` for all timing/debounce math; the emitted `Transition.at` is wall-clock
  (UTC) for the webhook `occurred_at`. Don't conflate the two clocks.
- **`run_out_groove` is reached directly from `playing`**, not via a second
  `silence`: a quiet stretch is an inter-track gap mid-side but the
  run-out on the last track, distinguished by the tracker's `at_end_of_side`
  signal plus residual surface noise above the adaptive noise floor. Quiet
  playing is told from gap/run-out groove noise by the rolling density of
  frames above `groove_noise_max_dbfs`, and the orchestrator holds a run-out
  event until it persists ~12 s (a quiet fade can blip into run-out and back).
- **Identify once per track, then track locally:** Record Keeper calls ACRCloud
  once `playing` is confirmed — deferred `sample_s` so the ring buffer
  holds actual music rather than the needle drop, retried up to
  `identify_max_attempts`, then re-emits the `playing` webhook with the track
  context. The call is **submit/apply, never inline** (`_submit_identify` and
  `_apply_identify`): a synchronous POST stopped the loop measuring audio, and
  a stall as long as an inter-track gap made that gap vanish outright — no
  silence, no resume, no boundary, no webhook. The clip goes out in one step
  and the answer is weighed in a later one, on the loop, where `_accept`,
  `_announce_seed` and `_segments.identified` all belong. **The seed is
  anchored to `captured_at`, never to the moment the answer arrived**: ACR
  measures its play offset against the clip it was sent, so anchoring to the
  reply slides every track start later by the whole round trip and drags the
  playhead, `at_end_of_side`, the overrun check and every observed duration
  with it. A gap landing on an in-flight identify **cancels** it — the clip is
  from before the gap and cannot be seeded into a side that has moved on — and
  the existing resume path re-schedules on what is left of the attempt budget.
  The cancelled call is **charged** to that budget: it went out and was paid
  for, and a quiet track flapping in and out of silence would otherwise cancel
  and re-schedule forever, spending an ACR call a flap without ever reaching
  the cap that exists to stop exactly that. The `state/tracker.py` playhead advances side/track from the Discogs
  tracklist between identifications to keep API usage low: a resume past 95% of
  the expected duration advances locally, before 50% is the same track, and the
  ambiguous band between asks ACR to arbitrate (`Resume.VERIFY`, at most once
  per track). Near a track's expected end the machine also arms a looser
  rolling music-density gap rule for short/noisy gaps the strict rules can't
  see; a playhead overrunning the track's duration with no gap seen (gapless
  segue) triggers one re-identify per track (`overrun_grace_s`). Don't add
  per-frame or periodic re-identification.
- **A weak match must be reachable from the playhead**
  (`orchestrator._reachable_from_playhead`): `min_score_in_collection` lets a
  weak fingerprint through on the strength of owning the record, but that only
  confirms the *release* — picking the wrong *track* of the right release is
  the common failure on albums whose tracks share material. So a match below
  the full `min_score` is accepted only onto the tracked track or the next one;
  otherwise it is dropped and the local playhead stands. Keep the constraint on
  weak matches only: a confident match must stay free to say the needle moved.
- **Missing Discogs durations are seeded from ACR** (`tracker.seed` adopts
  `ident.duration_ms`, scoped to the current `NowPlaying`): some releases list
  no durations at all, which would otherwise disarm the verify bands, near-end
  gap rule, and overrun check. A local advance into a still duration-less
  track spends its one identify immediately, and the verified-same suppression
  only applies when a duration is known. A seeded duration is never trusted to
  advance locally, though — ACR may have matched a different edit — so a
  resume past its expected end holds both events and lets ACR arbitrate.
- **Observed durations are measured and cached** (`catalog/durations.py`,
  `durations_cache.json`): a fingerprint-anchored track start to the next
  track's anchored start, recorded by the orchestrator when a boundary
  confirms (sides' last tracks excluded — run-out anchors under-measure
  fades). Cached medians fill duration-less tracklists on the next play as
  *trusted* durations; where Discogs lists a duration it stays authoritative,
  and `--durations-report` prints what to fix on Discogs.
- **A JSON cache is written through `catalog/cachefile.write_json`**, never
  `Path.write_text`: the Pi loses power by having its plug pulled, and a
  truncate-then-write leaves half a file behind — which both caches recover
  from only by discarding it, at the cost of a whole collection fetch or every
  duration ever observed. `write_json` writes beside the target, fsyncs, and
  renames over it, so the file is only ever the old contents or the new. Any
  new state a session keeps across restarts goes out the same way.
- **An unrecognized record refreshes the collection** (`catalog/refresh.py`):
  a full fetch costs one request per release, so the TTL pass answers "did
  anything change" but is too slow to answer "is this a record I bought this
  afternoon". A confident ACR match that no release fuzzy-matches asks for a
  targeted pass instead — the collection listing sorted newest-first, one
  request plus one per genuinely-new record — and the orchestrator holds the
  identification, re-matching it when `CollectionRefresher.generation` moves
  rather than spending another ACR call. The targeted pass is additive only;
  removals wait for the TTL. Keep the full pass on the TTL: it is the only
  thing that pulls Discogs *metadata* edits (a corrected duration) through, and
  `SIGHUP` forces one on demand.
- **The collection fetch keeps only vinyl** (`_is_vinyl`): a CD entry of the
  same album ties the fuzzy match and brings a sideless, often duration-less
  tracklist that starves the timing model.
- **The panel's two waveforms disagree about which bit is ink.** Under the
  bilevel waveform the "new" RAM bank alone is the image and a set bit is
  paper; under 4-gray the `(0x24, 0x26)` pair is a two-bit level with the
  opposite polarity (white `(0,0)`, black `(1,1)`). Black and white land on
  matching bits, so a strictly bilevel region survives inside a gray frame —
  which is the whole reason the progress band can still be partial-refreshed.
  **A partial update drives the whole panel, not the rows `_address_band`
  addresses**: the RAM window only says where written bytes land. What spares
  the rest of the screen is that both banks already agree there, holding each
  pixel at what it already shows. So after a gray frame `_render_gray`
  rewrites *the whole frame*, flattened to one bit in the bilevel polarity,
  into both banks (RAM only, no update). Resyncing only the band leaves paper
  at `(0,0)`, which the bilevel waveform reads as black-holding-black and
  drives dark, and the picture creeps into its own negative as the bar ticks.
  Don't let a midtone into the band — which is why the band holds the bar
  alone, and the running time sits above it rather than beside it: rectangles
  lose nothing to one-bit rendering, a numeral does. Don't narrow that resync
  back to the band either.
  That alone isn't enough, though: flattening makes every gray count as
  *unchanged*, and stock, unchanged does not mean undriven — `Lut_Partial`'s
  five ten-byte rows are the per-transition waveforms, and the held rows 0
  (black→black, `0x15`) and 3 (white→white, `0x08`) both carry drive, enough
  to take a held midtone the rest of the way to its pole on the first tick.
  So `_holding_lut` zeroes those two rows and `_render_gray` loads it after
  `init_Part`. Row 2 (white→black) is the bar's own growth and must stay.
  The bilevel path keeps the stock waveform, where that drive is invisible and
  helps hold a black solid. Waveshare's own
  `getbuffer_4Gray`/`display_4Gray` are unused: the first collapses two levels
  into one, and the second sends 163,200 single-byte SPI writes.
- **The panel's inactive margin is driven separately from the image**, by the
  Border Waveform Control register, and every one of the driver's inits leaves
  it somewhere other than white: the bilevel init follows the black→white row
  (so the margin flashes on each full frame), the 4-gray init follows
  black→black (solid), and `init_Part` holds VCOM (drifts across a run of
  partials). `_white_border` pins it to a fixed VSL — the pole the waveform's
  white-holding row drives to — and follows every init.
- **Sleeping the panel tears the bus down, and only `_wake_bus` builds it back
  up.** The driver's `sleep()` ends in `epdconfig.module_exit()`, which closes
  the SPI device and cuts the module's power pin, while `module_init()` — the
  only thing that opens either — runs once, in `EPD.__init__`. A later `init()`
  does not reopen it, so a woken panel takes an explicit `module_init()`.
  Parking the chip select costs the second half: `pinctrl set 8 op dl` makes it
  an ordinary output, and the SPI controller cannot assert a pin it no longer
  owns, so waking hands it back to its alt function (`a0`) rather than driving
  it to an idle high. Both failures land on the *first command after an idle
  sleep* — the bus reads as a closed descriptor, the mux as a panel that hears
  nothing — so keep every panel entry point going through `_wake_bus` first.
- **Type is shaped, and shaping needs fribidi present** (`typeset.font`): the
  bundled serif faces carry their kerning in `GPOS`, which only Pillow's Raqm
  layout reads, so the same string measures wider without it and wraps, steps
  down a size, or elides where it otherwise wouldn't — a layout difference, not
  a rasterization one, and far past the goldens' tolerance. Pillow compiles
  Raqm in but loads fribidi at runtime and falls back silently, so the layout
  engine is pinned to `RAQM` rather than left to what a machine happens to
  have: the image snapshot tests refuse to run without it, and a session
  journals `eink.unshaped_text` rather than quietly drawing something no golden
  shows. Linux packages it as `libfribidi0`; on macOS dyld finds it only
  through `DYLD_FALLBACK_LIBRARY_PATH` or `/usr/local/lib`.
- **A fixture is a journal.** `examples/*/data.jsonl` holds the same records
  a live run writes, plus the `truth.*` ones for what was actually playing —
  the only thing a journal can't record, since it holds what the pipeline
  *believed*. Nothing in an example is inferred where the session measured it:
  a track ACR named is timed by its fingerprint (`clip_start_t` plus ACR's
  `sample_end_time_offset_ms` less its `play_offset_ms` — reading the offset
  against the response's own `t` instead stretches every start by the ACR
  round trip), a track it didn't is timed by the level trace's music onset
  after the gap before it, and only a track with neither is extrapolated from
  durations. `truth.acr` carries every answer ACR gave — score, album, title,
  or no match — so a replay is answered as the session was answered rather
  than by an invented confident match; only a track the session never asked
  about gets one. Re-exporting is safe: ACR's own measurement may overwrite
  anything, nothing worked out around it overwrites a reviewed start. The
  replay ignores the config on an example's `session.started` and uses current
  `Config()` defaults, or a threshold change would stop showing up as an
  `expected.json` diff.
- **`docs/state-machine.md` mirrors the detection code.** When changing transition
  rules in `state/machine.py`, resume/identify behavior in `orchestrator.py`
  or `state/tracker.py`, or their config keys, update the diagrams and tables
  there in the same change.
- Targets Python ≥3.11 (uses `StrEnum`, `datetime.UTC`, stdlib `tomllib`).
