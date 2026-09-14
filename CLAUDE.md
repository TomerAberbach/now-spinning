# Now Spinning

## Commands

Everything runs through `uv` (the project's env/dependency manager):

```bash
uv sync                                # install runtime + dev deps (incl. dev group)
uv run now-spinning init               # write config.toml and .env here
uv run now-spinning                    # live capture (config.toml in this directory)
uv run now-spinning --replay side-a.wav -v    # offline WAV replay
uv run now-spinning --replay side-a.wav --loop  # replay, looping the file
uv run now-spinning --wav side-a.wav          # live capture, also saved to WAV
uv run now-spinning durations-report          # observed vs Discogs durations
scripts/journal                               # the newest journal on the Pi, as a timeline
scripts/journal --list                        # what journals the Pi has
scripts/rematch.py <journal.jsonl>            # re-run matching over its recorded answers
uv run python scripts/recommend.py --after <release-id>  # what it would suggest next
uv run python scripts/facts.py --rates        # what each side would end with, and how often
scripts/discogs <release-id>                  # the tracklist and credits Discogs serves
scripts/deploy-to-pi                          # sync + restart + verify (refuses mid-record)
uv run python scripts/migrate_names.py <install>  # rewrite an install's journals, history and config to the current names
uv run now-spinning -c other/config.toml      # an install in another directory
scripts/test tests/analyze/test_turntable.py  # run a single test file (prefer this)
UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py tests/notify/eink/test_eink_screens.py  # regenerate e-ink goldens
scripts/format                         # format Python and Markdown (CI runs it with --check)
scripts/lint                           # lint (CI gate; --fix applies what ruff can)
scripts/typecheck                      # type check (CI gate)
```

The four checks CI gates on are `scripts/format`, `lint`, `typecheck` and
`test`, each taking the underlying tool's arguments; CI runs those same scripts,
so a local pass is the CI pass. `ruff` does formatting and linting. No
black/flake8/isort. `mdformat` formats the Markdown, because `ruff` formats
Python alone. `.mdformat.toml` sets the wrap, and `scripts/format` accepts
`--check` alone, the one flag both tools take. `basedpyright` type checks
`now_spinning`, `tests` and `scripts` in strict mode; `typings/` holds the stubs
for the one dependency worth typing by hand (`sounddevice`).

## Layout

```
now_spinning/
  __main__.py        # CLI entry: load config, call each package's builder,
                     # signals, and the order things are entered in
  args.py            # parse_args and the Args it answers with: a Run over
                     # a LiveRun or ReplayRun source, or a Command (init,
                     # service-unit, durations-report). The command line
                     # alone, including which flags exclude each other
                     # (--wav is live-only, --loop is replay-only).
                     # Separate from __main__ so parsing is testable without
                     # building a process
  process.py         # the loop and composition root: build_signal,
                     # build_turntable and build_album_session compose the
                     # stack bottom up, and build_album_session returns an
                     # AnalysisStack holding every piece it made, so the tests
                     # and the replay drive the one wiring rather than copies
                     # of it. Process steps the album session on the audio's
                     # cadence and contains none of the analysis itself
  clock.py           # utc_now: the wall clock, read here alone. Everything
                     # taking a wall_clock defaults to it, and a replay
                     # passes its own clock at each. Imports nothing of ours
  thread.py          # to_thread: blocking work, off the loop, on daemon threads.
                     # Where it runs is this module's decision, not its
                     # callers': on_the_calling_thread() is the one override
  example/           # __init__.py is the example format (journal entries
                     # plus the truth.* a journal can't hold), replay.py drives
                     # the real Process.step over one, stubbing only the
                     # boundaries (clock, the level measurement, the source, the
                     # identifier, the Discogs fetch) and installing its virtual
                     # clock on the journal, and export.py the truth derivation
                     # that turns an album session's journal into one. In the
                     # package rather than in tests/, because
                     # scripts/export_example.py runs it too
  config.py          # pydantic-settings: config.toml + the .env beside it,
                     # validated at startup, with every path in it resolved
                     # against the config file's own directory
  install.py         # what an install is made of rather than what a process
                     # does: `init` writing the starting files out of
                     # templates/, and the systemd unit for the install it is
                     # run from
  templates/         # the starting config.toml, the .env stub and the service
                     # unit, shipped in the wheel because an install from an
                     # index has no checkout to copy them from. config.toml
                     # documents every setting, in place. The readme doesn't
                     # repeat them
  service.py         # what the service manager is told: sd_notify readiness,
                     # watchdog pings, and holding the start deadline open
                     # across the cold-cache collection fetch (all no-ops
                     # outside systemd), plus the startup checks whose answer
                     # belongs in the journal (warn_if_clock_is_unset)
  files.py           # write_json: the crash-safe write every on-disk cache uses,
                     # read_json: a file read or answered nothing, and
                     # CacheFile: both over one path, journaling a write that
                     # fails once until one succeeds again
  http.py            # open_client: the one client every service is reached
                     # through, with per-phase deadlines and a transport a
                     # test stands in for the network
  generation.py      # SessionGeneration: what the session believes is playing,
                     # as a number offloaded work stamps and checks before it
                     # lands
  offload.py         # Offloaded: one task, stamped with what the session
                     # believed when it went out. The staleness rule, written
                     # once; what a failure is worth stays with each caller
  recommend.py       # what to put on next, ranked: a pure function of the
                     # collection, the history and the record that just played, so
                     # an ordering can be checked offline (scripts/recommend.py)
  playback.py        # PlaybackEvent and its kinds, NowPlayingSnapshot (a
                     # ReleaseInfo, a TrackInfo, the offset and what follows):
                     # what sinks receive, and EventOutlet: where the analysis
                     # hands them. Above both packages rather than inside
                     # either, because it is the vocabulary they agree on —
                     # analyze/ produces these and notify/ consumes them, and
                     # it imports nothing of ours so both can depend on it
  audio/             # __init__.py (Pcm, and replay_source/live_source: the
                     # source a run reads, with the hardware imports inside),
                     # source.py (the AudioSource ABC and the ring buffer),
                     # device.py (DeviceAudioSource: live capture), levels
                     # (in-band dBFS + noise floor), clips, wav.py
                     # (WavAudioSource: WAV replay, and WavWriter: --wav, live
                     # capture also saved to WAV)
  identify/          # identification.py: Identification and the Identifier ABC,
                     #   all any layer above knows about identifying a clip. ACRCloud
                     #   is named nowhere else
                     # + acrcloud.py: HMAC-signed multipart identify request (no SDK),
                     #   the one Identifier
                     # + __init__.py: build_identifier, the one place that
                     #   constructs it, from the identify section and the secrets
  collection/        # __init__.py (build_collection: the LiveCollection a
                     #   process reads and the source it was fetched from, and
                     #   durations_report: observed against published, as the
                     #   text the CLI prints, both from the discogs section
                     #   and the secrets)
                     # + collection.py (the Collection ABC every caller depends on,
                     #   and InMemoryCollection: a list of releases and nothing
                     #   else)
                     # + matching.py (Query: what the collection is asked
                     #   about, Reading: one release and track a search of the
                     #   collection found, Readings: what it found once it found
                     #   something, and find: the search itself)
                     # + titles.py (the title grammar: which titles count as
                     #   the same piece)
                     # + live.py (LiveCollection: the collection a running
                     #   process reads — the background fetch, full on the
                     #   cache TTL and targeted when a record goes
                     #   unrecognized, and the observed durations laid over
                     #   the tracklists matching runs against, stamped from
                     #   the clock it is handed)
                     # + source.py (the ReleaseSource ABC: where releases come
                     #   from, naming no service, ContactSource: where a
                     #   company's contact block comes from, WorkSource:
                     #   where works come from, and AsPublished: the fetched
                     #   view before anything overlays it)
                     # + cache.py (the ReleaseCache ABC: where releases are
                     #   kept between processes, JsonReleaseCache, and
                     #   load_or_fetch_collection over a source and a store)
                     # + durations.py (observed-duration cache and mismatch report)
                     # + pacing.py (Pacer and RateLimit: the spacing of
                     #   requests to a service that counts them, shared by
                     #   every client of one identity)
                     # + work.py (Work, WorkCredit and WorkFacts: what a
                     #   collection holds about the compositions its tracks
                     #   are recordings of)
                     # + works.py (WorkCache: what was learned per credit
                     #   and title, kept between processes and laid over the
                     #   tracklists; facts_of: what the works found under a
                     #   title say about a track; Lookups: a pass's memory
                     #   of what it asked the source; WorkLearning: the pass
                     #   that fills the cache)
                     # + musicbrainz/ (the MusicBrainz API alone: api.py
                     #   transport, pacing and the 503 retry, documents.py
                     #   what a work and an artist document mean,
                     #   __init__.py MusicBrainzSource, the WorkSource,
                     #   holding one connection for its lifetime. Knows
                     #   nothing about matching)
                     # + discogs/ (the Discogs API alone: api.py transport and
                     #   pacing, documents.py what the documents mean,
                     #   __init__.py DiscogsSource, its two passes and the
                     #   company page it serves as a ContactSource, under the
                     #   same token and pacing. Knows nothing about matching)
                     # + release.py (Release/Track, what a collection holds,
                     #   both dict codecs of one, and release_of: the release
                     #   a journal's collection.release entry describes)
                     # + places.py (Place, miles_between two of them,
                     #   PlaceCache: the places looked up so far, answering
                     #   Place or Unplaced, and Geography: what a shape reads
                     #   to name a distance)
                     # + geocode.py (the Geocoder ABC, NominatimGeocoder, and
                     #   address_queries: the lines of a contact block worth
                     #   asking a geocoder about)
  journal/           # the journal (see docs/journal.md): entries.py (one
                     # frozen dataclass per kind, each with its log level and
                     # its terminal rendering) + writer.py (JournalFile: one
                     # open file, JSONL + logger, hold/rotate, and nothing
                     # about names) + segments.py (which file: the split rule,
                     # the naming and the pruning, driving a JournalFile it is
                     # handed)
                     # + __init__.py (the process journal: composes those two
                     # and is the whole surface a caller sees)
                     # + reader.py (a journal read back: raw lines, lines
                     # parsed through entries.parse into the type each kind
                     # declares or Unknown, and the one layout of a level
                     # trace). Imports nothing of ours
  analyze/          # the three analysis layers, each composed over the one below
                     # and reading only its neighbour's public API:
                     # audio_signal.py (layer 1: the AudioSignal ABC layer 2
                     #   drives, and AudioSourceSignal: the source, level
                     #   measurement, the noise floor, block classification,
                     #   the level trace,
                     #   the source's dropped-block report),
                     # turntable.py (layer 2: the Turntable ABC layer 3 drives,
                     #   TurntableState/TurntableTransition and the transition
                     #   rules alone in SignalTurntable, which drives layer 1 so
                     #   the floor learns in the right states),
                     # album_session.py (layer 3: the sequencing of decisions —
                     #   the overrun check, the playhead, what a seed or
                     #   a resume changes — composed over the modules below
                     #   that each hold one) + holds.py (GapHold and
                     #   RunOutHold: the gap held until a resume proves it
                     #   real and the run-out held until it survives its
                     #   window) + playhead.py (the local playhead: NowPlaying,
                     #   and the readings a match could still be, held against
                     #   one anchor until a track only one of them has settles
                     #   it; seed reports what it changed)
                     # + acceptance.py (whether an identification stands: the
                     #   confidence bars and the playhead's reach. Stateless and
                     #   clockless, so a verdict depends on nothing but the
                     #   answer, the config and the playhead handed in)
                     # + duration_observer.py (DurationObserver: the track being
                     #   timed toward an observed duration, and which anchors
                     #   are trusted. The album session says which moment is
                     #   which; the span holds it)
                     # + identify_scheduler.py (when to ask the identifier,
                     #   retries/deferrals/cancellation, and whether an answer
                     #   still applies. A peer of the layers, not one of them)
                     # + resolve.py (where identification meets the collection:
                     #   Resolution and the Resolver callable, the fuzzy match,
                     #   run off the loop, and the only place the two are
                     #   composed)
                     # + held_identification.py (HeldIdentification: the one
                     #   unrecognized identification kept back for a collection
                     #   that might yet grow into it)
                     # + playback_reporter.py (PlaybackReporter: state
                     #   vocabulary in, sink vocabulary out through an
                     #   EventOutlet, and the memory of what the sinks have
                     #   already been told that the translation needs.
                     #   StampedTransition: a transition
                     #   stamped with what was true when it happened, for an
                     #   event held back)
  facts/             # what a side can end with, ranked: fact.py (Fact,
                     # FactShape, FactGroup, MIN_COLLECTION: the collection
                     # size below which no shape ranks a record against it, and
                     # the FactContext a shape reads: the
                     # plays, the window, the zone and the geography, never a
                     # whole history), titles.py (which
                     # titles count as the same piece, at two bars), and a
                     # module per group holding its shapes (played.py, ahead.py,
                     # record.py, collection.py, history.py)
                     # + __init__.py (the catalog and the ranking, the whole
                     # surface a caller sees). Pure, like recommend.py: it
                     # reads no file, no clock and no collection, so a catalog
                     # can be run over a real collection offline (scripts/facts.py)
  history/           # the listening history: a line per track played, a file
                     # per month, never pruned. What the analytics read, as
                     # against the journals. files.py (where a line goes, how
                     # it gets there, and the one spelling of the release
                     # field, internal to the package) + listens.py (the line
                     # a listen leaves, and the correction that rewrites it)
                     # + playbacks.py (the line a playback leaves)
                     # + suggestions.py (the line a suggestion leaves)
                     # + facts.py (the line a fact leaves, and what it was)
                     # + reader.py (the history as the questions asked of it:
                     # when each record was last played, and how far back the
                     # account goes). Above notify/ because facts/ and
                     # recommend.py read it. The format is the package's
                     # business, and a caller receives neither a line nor a
                     # file
  notify/            # __init__.py (build_dispatcher: the sinks whose sections
                     #   are on, and the enricher over the fact finder and the
                     #   recommender the config asks for)
                     # + sinks.py (the EventSink ABC, with the stop deadline in
                     #   its contract, and the EventDispatcher: fan-out in
                     #   order, isolating failures, leaving out a sink whose
                     #   start raised, and filling an ending in on a task while
                     #   what follows waits behind it)
                     # + endings.py (EndingEnricher: the fact a side ending is
                     #   worth and the suggestion a record ending is, asked on
                     #   the way to the sinks rather than by the analysis)
                     # + fact_finder.py (CollectionFactFinder: the collection,
                     #   the history and the places a shape reads, gathered off
                     #   the loop, and PlaceLocator: the home, the place cache,
                     #   the contact source and the geocoder, one optional value
                     #   because an install with no location has none of them)
                     # + webhook.py (webhook sink: payload build + retry/backoff POST queue)
                     # + recommender.py (the Recommender ABC and the one that
                     #   ranks a collection against a history. Not a sink: the
                     #   enricher asks it on the ending that finished a record,
                     #   so the answer rides on the event every sink receives)
                     # + history.py (the history sink: a HistoryLedger that turns
                     #   the events into the appends and replacements a listen
                     #   takes, and the EventSink that writes them on a thread)
  notify/eink/       # optional Waveshare e-ink now-playing panel sink; bundles
                     # fonts/ + images/. screen.py (event + what last played ->
                     # CardScreen/StatusScreen/BlankScreen/HeldScreen, parsing a
                     # NowPlayingSnapshot
                     # once, on arrival), schedule.py (the refresh schedule,
                     # pure: RefreshPolicy, PanelState and its timers, the
                     # partial/full/skip verdict and the transitions between
                     # states, so a decision is testable without a panel),
                     # sink.py (the EventSink: the queue, the worker task, the
                     # clock, the thread hops, the journal and the panel,
                     # holding one PanelState it replaces per turn), render.py (screen -> frame,
                     # quantized to 4 gray levels; progress Strip flattened to bilevel),
                     # card.py + status.py (the two kinds of screen; a
                     # status is an icon, a headline and up to two tagged
                     # lines: what last played and the suggestion),
                     # typeset.py (type/spacing scale, measuring, wrapping, fitting),
                     # icons.py, panel.py (the panel), selftest.py (python -m ...)
tests/               # a package mirroring now_spinning's layout, one test_*.py
                     # per module; no hardware or network needed. Shared helpers
                     # sit at the root and import as `tests.<name>`:
                     # conftest.py restores the process journal after every
                     # test and opens one on request (`journal_file`);
                     # fakes.py holds the stubs an album session is built from
                     # and a builder that keeps every collaborator, so a test
                     # drives the turntable or the playhead it composed rather
                     # than reaching into the album session for what it handed
                     # in;
                     # goldens.py compares rendered screens to committed PNGs;
                     # paths.py locates examples/. collection/fakes.py holds
                     # the stubs a collection test is built from
examples/            # real album sessions in journal format (see examples/readme.md);
                     # created from their journals via scripts/export_example.py;
                     # <example>/eink/ holds golden e-ink renders (image snapshot tests),
                     # screens/ the edge-case screens no session produces
scripts/             # the CI gates, runnable locally (format, lint, typecheck, test)
                     # + pi-setup (the Pi bootstrap, curl-able and needing no
                     # checkout), sync-to-pi (a checkout on the Pi, for a
                     # change that isn't released) and deploy-to-pi (sync,
                     # restart and verify it took, refusing mid-record), all
                     # sourcing pi-env (which Pi, set by NOW_SPINNING_PI, and
                     # where the install is on it)
                     # + read_journal.py (an album session as a timeline),
                     # rematch.py (what matching would make of a journal's
                     # recorded answers today, ranked by the resolver's own
                     # function), recommend.py (what would be suggested next,
                     # from a collection cache and a history), facts.py (what
                     # each side of each record would end with, and --rates:
                     # how often each shape can speak, which is the rarity it
                     # declares) and discogs (what the API actually serves for
                     # a release) + export_example.py (argv and printing over
                     # example/export.py) + install_args.py (the collection and
                     # the history every offline script reads from an install)
.github/workflows/   # ci.yml: format, lint, types, full pytest on 3.11-3.13 x ubuntu/macOS
                     # (macOS installs fribidi, or the e-ink goldens don't run)
docs/                # everything readme.md's "Docs" section links out to:
                     # hardware.md (the parts, the wiring, the panel and its
                     # care: what a thing must be, not what to run),
                     # setup.md (blank SD card to running service, debugging a
                     # past album session: the steps, in order), state-machine.md
                     # (Mermaid diagrams of states, transition rules, identify flow),
                     # webhook.md (the payload, its fields, delivery),
                     # journal.md (the journal: format, entry kinds,
                     # message style), facts.md (what a side ends with: the
                     # groups, the ranking, and what it refuses to say)
```

## Glossary

@glossary.md

## Conventions & constraints

- **Secrets are stored in `.env` only** (`ACR_*`, `DISCOGS_TOKEN`).
  `config.toml` holds non-secret settings. Both are gitignored, and
  `now-spinning init` writes them from `templates/`.

- **The config file's directory is the whole of the install** (`config.py`'s
  `_root_paths_at`). It is installed from PyPI, so there is no checkout to be
  run from and no working directory to resolve against: a relative path in the
  config (a cache, the journal directory) is resolved against the config file's
  own directory, and the secrets are read from the `.env` beside it rather than
  from an ambient one. So nothing of ours reads a working directory, an upgrade
  touches nothing the user owns, and a new path setting must be rooted there
  like the others. A path setting that is already absolute is left where it
  points, so rooting every one of them is safe. The unit still sets
  `WorkingDirectory` to that directory, for `lgpio`: it creates its notification
  FIFO under a relative name, and a service started in `/` cannot write there,
  so every `gpiozero` pin factory fails in turn and the panel comes up disabled.

- **A published release names no dependency by URL** (`pyproject.toml`). PyPI
  rejects that metadata, on PEP 440's rule that a public index should not serve
  direct references, so the panel drivers cannot come from Waveshare's repo, the
  only place they publish them. The `eink` extra takes `waveshare-epaper`
  instead, a redistribution of the same files, pinned because it is a snapshot
  of Waveshare's repo taken by a third party while `eink/panel.py` is written
  against particular waveforms and registers. Diff its `epd13in3k.py` and
  `epdconfig.py` against Waveshare's own before moving the pin. `[eink] driver`
  names one of its modules, imported at runtime through `epaper.epaper`, so
  nothing builds against it. Its metadata declares `RPi.GPIO`, which its
  Raspberry Pi path never imports (`epdconfig.py` drives the panel through
  `gpiozero` and `spidev`, both listed beside it in the extra), and which
  publishes wheels for armv6l alone, so 64-bit Raspberry Pi OS compiles it from
  source to install a library nothing loads. Nothing published can drop a
  dependency of a dependency, so it is dropped in three places that must move
  together: `[[tool.uv.dependency-metadata]]` for the lock, and a
  `RPi.GPIO; sys_platform == 'never'` override file in `scripts/pi-setup` and in
  CI's Package job, for an install off the index.

- **A file the user needs a copy of ships in the package** (`templates/`), and
  `now-spinning init` writes it out. An install from an index has no checkout,
  so a file left in the repo root is one nobody who installed it can reach.

- **Everything logged is journaled** (`journal/`, and docs/journal.md). Every
  process appends JSONL entries on the audio's own time base, and each terminal
  line is one entry's `message()`. So only `journal/writer.py` emits log lines.
  To emit one, add an entry type in `journal/entries.py` and
  `journal.write(...)` it. `__main__` configures the root logger and
  `entries.py` sets each entry's level, and neither logs. Three rules follow.
  The journal is **never filtered by log level**, since `-v` controls only what
  reaches the terminal while a production process still journals every
  debug-level decision. **`[journal] enabled` is about the files alone**: an
  entry renders to the terminal whether or not one is open, because
  `JournalFile.write` logs first and appends only `if self._file is not None`.
  So a feature must never journal an entry to get a log line, nor stay quiet
  because files are off. And messages follow one shape,
  `Statement[; consequence] [(key=value, ...)]`: sentence case, no trailing
  period, numbers and flags only in the trailing group, `Artist — "Title"` for a
  release and `A1 "Title"` for a track. `tests/journal/test_journal.py` checks
  that shape.

- **Only a section's `enabled` turns an optional feature off, and it defaults
  off.** A setting left unset is a default, never a disabled feature, so an
  enabled `[webhook]` must contain a `url`. A disabled feature is **absent, not
  present and silent**: `notify.build_dispatcher` builds neither `WebhookSink`
  nor `EinkSink` unless its section is on. So nothing downstream contains an
  `if disabled` branch, and a journal records nothing about a feature nobody
  asked for. Defaulting off keeps a feature from running on settings nobody
  wrote down, and makes `templates/config.toml` the recommendation of what to
  turn on rather than a copy of the defaults. `now-spinning init` writes it, so
  a fresh Pi still comes up with the journal, webhook, and panel on. Options
  within a section use a different idiom: a bool (`grayscale`, `levels`) or a
  zero that means off (`min_progress_refresh_s`).

- **A journal is read with `scripts/journal`, and a matching change is checked
  with `scripts/rematch.py`.** The first pulls the newest journal off the Pi and
  prints it as a timeline with the level trace dropped and the identify
  identifications expanded; the second re-runs matching and acceptance over a
  journal's recorded answers, so "does this fix that session, and do the ones
  that worked still work" is one command rather than a scratch harness. Neither
  needs a turntable. `scripts/deploy-to-pi` is what puts a change on the Pi: it
  verifies the service actually runs from the synced checkout, since it runs
  from a `uv tool` install that picks a sync up only while it is editable, and
  it refuses while a record is playing, because a restart cuts the album
  session's journal short and resets the playhead.

- **A fact says what the sleeve and the last twenty minutes could not**
  (`facts/`, and docs/facts.md). A side ending is a listener holding the record
  while they flip, so a shape that reads the label back to them, or summarizes
  what they just heard, is cut however true it is. Three rules follow. **No
  shape claims anything about the time before `began_at`**: a record with no
  listen in the history was played at some unknown moment before anything was
  watching, which nothing can tell from never, so the words *never*, *ever*,
  *first* and *yet* are banned and every count and gap names its window. **A
  shape's "fires when" is checkable**, so a fact that would be false is never
  built rather than being built and filtered. And **a fact states a measurement,
  never a verdict on one**, because a threshold written into a sentence is wrong
  for every record it was not tuned on. The ranking holds a shape already said
  about this record behind everything else, then prefers the group used least
  recently, then the rarest shape; the first two read the history, so an install
  without one ranks on rarity and repeats itself. `rarity` is declared per shape
  and comes from `scripts/facts.py --rates` over a real collection, so re-run it
  when the catalog or the collection changes. A distance is read off
  `FactContext.geography`, which is `None` on an install that configured no
  location, so a shape names the place alone rather than a distance nobody can
  measure. A shape that ranks the record against the collection fires only at
  `MIN_COLLECTION` records or more, because "the only Modal record" in a
  collection of five is the collection being small.

- **The history is what the analytics read; the journals are the account of one
  album session** (`history/`, written by `notify/history.py`, and
  docs/history.md). A journal records how an album session was decided, costs
  hundreds of kilobytes a record, and is deleted once `max_sessions` newer ones
  exist. The history records what was listened to, costs ~300 bytes a track, and
  is never pruned, because it is what the analytics are of. The sink appends and
  fsyncs a line at a time, so a pulled plug costs the last line rather than the
  file, and only a correction rewrites one (through a temp file renamed over,
  never in place). **A line records what happened, never a verdict on it**: how
  long the track ran and the duration the release publishes. A threshold written
  in would be wrong for every session already recorded. A new field is additive
  and `v` moves only when an existing one changes meaning.

- **Leave `[journal] enabled` on for every process, and pass `--wav` per
  process.** A record's journal is ~500 KB against the ~400 MB of its audio, and
  `max_sessions` bounds the journal directory. Audio is needed only to change
  the layer below the journal: how levels are measured, or what clip goes to the
  identifier. The journal alone covers everything downstream of levels and
  identifier responses.

- **One journal per record played, not per process** (`journal/segments.py`):
  the service runs for months, so a journal per process grows without bound,
  past a gigabyte a year. `max_sessions` never bounds a directory holding one
  file. The boundary is idle but cannot be drawn there, because side B after
  side A crosses idle like a different record going on, and only what plays next
  distinguishes them. So a needle drop **holds** the journal, and the
  identification settles where the held entries land. The open file takes the
  next side, a re-drop at or past where the side had got to, or an onset that
  never became music. A new one takes a different record, a side out of order, a
  side nothing could identify, or a re-drop behind where the side had got to,
  since a side put on again is the next playthrough and a playthrough is what a
  file holds. A hold outlasting the identify attempts settles as unidentified,
  so a crash loses at most that. `t` keeps one origin across every file of a
  process, because an entry's own `clip_start_t` must stay comparable with the
  `t` beside it, while `seq` restarts per file. Files lead with their timestamp
  so `prune` can sort them chronologically. `prune` deletes unnamed journals
  first, because a restart loop leaves one per boot and would otherwise evict
  every named journal in minutes, and it never deletes the open file, which an
  unidentified side leaves unnamed and sorted first.

- **Where the files divide arrives through `journal.*`, like a record does**
  (`journal/__init__.py`): the boundaries are drawn from playback, so `album`
  calls `journal.playback_began`, `journal.identified` and
  `journal.playback_ended` the same ambient way it calls `journal.write`. No
  layer carries a journal object, and none holds an `if journaling` branch: with
  `[journal] enabled` off there is no segmenter and the calls are inert. Keep
  `hold`/`commit`/`rotate`/`rename` off that surface — they are the file
  mechanics `segments.py` drives, and a caller that reaches them is placing
  entries behind the segmenter's back. `journal.write_once` is the one bounded
  by a file rather than by the caller: whoever writes an entry once per journal
  (the tracklist in force) must not keep the set that decides it, because only
  the journal knows when a file rotated out from under it.

- **Idle is traced coarsely** (`analyze/audio_signal.py`'s `LevelTrace`): the
  level trace is most of a journal's bulk, and a turntable is idle except while
  a record plays. Per-block idle costs ~12 MB a day to record that the room was
  quiet. Each journaled idle level is the loudest block of an
  `idle_level_period_s` window, since the trace exists to show what crossed a
  level bound and a mean would hide a needle drop that failed to register.
  `Levels.block_ms` contains the resolution the entry was written at, because
  the stride varies between entries. `journal.reader.trace` is the one layout of
  a trace, laying each entry out at its own stride, and every reader goes
  through it.

- **The program is one asyncio loop, and blocking work goes to a thread**
  (`thread.py`). The executor exists because some work cannot be a coroutine:
  PortAudio's callback is a foreign C thread, the e-ink panel is seconds of
  blocking SPI, and an fsync of a cache blocks however it is written. Reach them
  with `thread.to_thread`, never `asyncio.to_thread`, because the two differ at
  interpreter exit. Both a `ThreadPoolExecutor` and asyncio's default one join
  their workers at interpreter exit, so the process cannot go down until the
  last job comes back. `thread`'s private executor runs each job on its own
  daemon thread and leaves a hung job behind. An appliance the service manager
  is restarting must be able to exit with a job still running. The coroutine
  interface is at the session layer only. Underneath, blocking work is still
  blocking, and asyncio stops the loop waiting on it. **Where a job runs is
  `thread`'s decision, not its callers'.** `thread.on_the_calling_thread()` is
  the one place that answers differently, for a replay that wants every step
  reproducible to the block. It was three
  `mock.patch.object(module, "to_thread", ...)` calls, one per module that had
  imported the name — and the third was found only by debugging a replay that
  had silently stopped reproducing. Never add a fourth.

- **Offloaded work follows staleness rules**, because the album session moves
  while it runs. (1) The coroutine closes over copies (the clip, the attempt,
  the capture time) and never reads mutable analysis state. (2) Anything
  compared against the previous state is read fresh at apply, so
  `context_before` is read there and not at submit. (3) Anything the result
  anchors in time uses `captured_at`, never the moment it returned. Breaking
  this one corrupts data silently rather than failing (see the identify bullet).
  (4) The loop-side guard is re-checked at apply: the session's generation
  (`generation.py`), bumped on playhead reset, on the transition to `IDLE`, and
  on each accepted seed. A mismatch drops the result and journals `work.stale`.
  It is one object shared by whoever offloads and whoever concludes, rather than
  a number threaded through each call: the analysis bumps it, the peers stamp
  and compare, and a second offloaded thing joins the same counter instead of
  growing one that can drift.

- **The analysis is three layers, composed, and each may reach only its
  neighbour** (`analyze/`). `audio` classifies the signal, `turntable` the
  turntable's state, `album` what is on the platter. Each drives the one below
  rather than being handed its output, and reads only its public API. A layer
  may forward a lower one's capability through its own API (`clip()` for
  identification, `start`/`stop`/`flush` for the lifecycle), but never hand out
  the lower object itself. **`clip()` is the only forward that passes data**,
  and adding a second is a design decision rather than a patch: many reasonable
  calls erode the rule faster than one bad one, and a layer 2 whose API is layer
  1's plus states adds nothing. `AlbumSession.state` is the one other forward,
  and it carries no data from layer 1: it is layer 2's own conclusion, which a
  replay must record and had been reaching through two private attributes for.
  **The layers are built by the composition root and driven by each other**
  (`process.build_signal`, `build_turntable` and `build_album_session`, which
  returns an `AnalysisStack` of every piece it made). Each still reaches only
  its neighbour; what a layer no longer does is construct the one below it, so a
  caller can hand any piece in already made (a scripted `Turntable` in the
  tests) and holds the turntable or the playhead it composed rather than
  exhuming it from the album session. Each layer takes the config sections it
  reads rather than the whole `Config`, and the level trace is journal policy
  built in `build_signal` and handed to layer 1 like the measurement. The
  source's health (`stalled`, `finished`) is not forwarded at all, though it
  was: `__main__` builds the source and hands it to `Process`, so the loop reads
  the flags off the object it already holds rather than through three
  pass-through properties. Layer 1 still owns the source's lifecycle; the loop
  only observes it, and never reads audio from it. What the layer below cannot
  determine is passed downward rather than returned upward: a `SideExpectation`,
  since only the tracklist distinguishes a run-out groove from an inter-track
  gap, and whether the noise floor may learn from this block, since it must not
  learn from music or from the gaps between tracks. They are parameters, not
  back-edges. **`AudioSignal.classify` is one call**: measuring, folding the
  level into the floor and classifying against it happen in a fixed order, where
  the floor takes the current level before that level is compared against it. An
  ordering split across two calls would be a convention someone tidies away,
  shifting every threshold decision by a block.

- **Identification is a peer, not a layer** (`analyze/identify_scheduler.py`).
  It requires PCM rather than states, so it is beside the stack, holding the
  clip it was forwarded. The caller supplies `resolve`, where identification
  meets the collection (`analyze/resolve.py`), and the schedule carries what it
  produced without reading it, so `identify/` names `collection/` nowhere. The
  fuzzy match still happens inside the identify task, off the loop, without
  Discogs entering the layering. **The identifier says how a call ended, and the
  schedule decides what that costs** (`identify/identification.py`):
  `Recognized`, `Unrecognized`, `ClipUnusable`, `Refused` or `Unreachable`. The
  schedule answers with an `IdentifyAnswer`: `Identified`, holding the
  identification, its readings and when the clip was captured, or
  `Unidentified`, holding the outcome and the attempt and no moment, because
  nothing in it places anything in time. Before the union one `None` stood for
  every ending but a match. That let attempts leak, because an attempt counted
  for a call that reached no fingerprint leaves the track unidentified once the
  refusal lifts, and it forced the rule to be enforced half in the client and
  half in a pre-check that could not see it. The scheduler's `refused` waits a
  refusal out and counts nothing. A refusal costs no attempt and releases
  whatever the album session was withholding, because nothing is arbitrating for
  as long as it lasts. The client keeps its own cool-off deadline even so: a
  refusal reaches the schedule as an answer, and an answer can be dropped by a
  gap or a needle drop, but the client has still been told no. **What the album
  session does to the schedule is one call per intent**: `interrupt` keeps the
  attempt count, `abandon` discards it, `aclose` waits for the call to stop.
  Each replaced a pair whose order was required and unstated, because dropping
  the call is what counts the attempt, so suspending first forgot it.

- **No layer reads the clock. `now` is always a parameter.** The examples replay
  on a virtual clock injected at `Process.step`, so a layer object calling
  `time.monotonic()` itself silently produces plausible, wrong example output
  rather than failing.

- **Event sinks are the plugin point** (`notify/sinks.py`): anything reacting to
  playback events (the log, the webhook, a now-playing panel) implements the
  `EventSink` ABC and joins the `EventDispatcher` list in
  `notify.build_dispatcher`, and `__main__` enters the dispatcher on its own
  exit stack. `start`, `stop` and `handle` are coroutines awaited on the
  analysis loop, so `handle()` must not block it. `start` and `stop` default to
  doing nothing, so a sink owning no task, device or connection implements
  `handle` alone. `start` raises where the sink cannot be opened, and the
  dispatcher then delivers nothing to it. `stop` takes the deadline in its
  signature, and the dispatcher stops every opened sink together under one
  budget. Slow I/O must run on a task or thread the sink owns (see
  `WebhookSink`). The dispatcher isolates sink failures and keeps the events in
  order: an ending worth a fact or a suggestion is filled in on a task
  (`notify/endings.py`) and whatever follows waits behind it, so the analysis
  step never waits on the history or the geocoder. The dispatcher asks through
  the `Enricher` ABC's one method, `enrich`, which answers the coroutine that
  fills the ending in, or `None` where it goes out as it is, so the dispatcher
  starts a task only for an ending that has one. The analysis sees only the
  `EventOutlet` ABC in `playback.py`. The dispatcher hands over one event and
  nothing about the ones before it: a sink that wants its predecessor remembers
  it, which is what both of them did anyway when the parameter existed.

- **`sounddevice` is imported lazily** inside the functions that use it, not at
  module top, so the test suite and the file-replay path run without
  PortAudio/hardware. Keep new hardware imports lazy too.

- **Every HTTP call is ours, over `httpx2`**, pinned rather than floored because
  it is young and releasing fast. ACR's SDK is a compiled C extension awkward to
  build on ARM, and `python3-discogs-client` is synchronous: a pass over the
  collection is a request per release, and each one either stopped the loop or
  occupied a thread for as long as the service took to answer. Both contracts
  are small enough to sign and page ourselves. The rate limit each service
  imposes is then ours to respect: a Discogs pass spaces its requests, and a
  refused identifier call puts that client on a cool-off.

- **A test reaches only what a caller outside the package may reach.**
  `reportPrivateUsage` applies to `tests/` like everywhere else, and there is no
  suppression left to add back. What a private access asks for has one of four
  answers. A test that drives an object step by step goes through the public
  driver its own worker or loop uses (`Process.step`, `AlbumSession.step`,
  `EinkSink.step`), with the collaborator that decides what a step sees handed
  in (`tests.fakes.ScriptedTurntable`). A test that reads state asserts on what
  the state produced, through the test double that received it, or on a property
  the thing is entitled to expose (`EinkSink.showing`). A test that cannot wait
  out a duration is handed a shorter one, as a setting on an object rather than
  a patched module constant (`RefreshPolicy`, `discogs.RateLimit`,
  `ServiceNotifier(start_extension_s=...)`); a constant nothing needs to shorten
  stays private and unasserted, because a value compared against the constant
  that produced it cannot fail. And a decision worth testing on its own is
  extracted stateless and public, as `analyze/acceptance.py` was and
  `eink/schedule.py`'s `PanelState` and `bar_advancing` now are. Reaching a
  private name is none of those, and says the interface is missing something.

- **An interface is an ABC, and an implementation says which one it
  implements.** Every implementation here is our own class, so a structural
  `Protocol` bought nothing a base class doesn't and cost the declaration: a
  reader of `WebhookSink` could not see that it was a sink, and an interface
  mirrored in the layer above it (`Signal`) drifted from its implementation with
  nothing to say so. Defaults live on the base — `EventSink.start` / `stop` —
  rather than being written out empty at each implementation. A `Protocol` is
  right again only for something we cannot subclass, and the import direction
  alone is not a reason for one: where a base class would have the wrong module
  import the right one, the base class moves to a module of its own
  (`collection/source.py`).

- **`audio.source.AudioSource` is an ABC.** `DeviceAudioSource` (live) and
  `WavAudioSource` (WAV replay) are interchangeable. When reading audio, depend
  on the base class, not a concrete source. `finished`, `stalled` and
  `dropped_blocks` are properties on every implementation, including the ones
  answering with a constant, so a reader never has to know which kind it was
  handed.

- **Levels are measured in-band, not broadband** (`audio/levels.py`
  `band_rms_dbfs`, 300 Hz – 5 kHz). Rumble and warp are below that band and are
  often louder than the music, so a quiet passage and a silent groove read alike
  broadband. That is the failure that made a symphonic record flap between
  `playing` and `silence` every few seconds. In-band, gaps and run-out land on a
  groove floor near −83 dBFS across every measured record while the quietest
  playing stays above −60. Every `[turntable]` level bound is in this domain and
  is 20–30 dB below its broadband equivalent. Don't mix the two.
  `examples/*/data.jsonl` level traces are in-band too.

- **The wall clock lives in `analyze/playback_reporter.py`, and nowhere else
  above it.** `SignalTurntable.step` takes a monotonic `now` for all
  timing/debounce math, and a `TurntableTransition` carries states and, into
  `playing`, the time-base moment the music began — never a clock reading. The
  calendar instant a sink reports (`occurred_at`) is stamped where sink
  vocabulary begins, from a clock `build_album_session` was handed and defaults
  there alone, so a replay's timestamps are as reproducible as the rest of it.
  What an ending is worth is asked on the notify side (`notify/endings.py`) with
  that instant, and `FactFinder` and `Recommender` require it rather than
  reading a clock. Don't conflate the two clocks, and don't reach for a second
  wall clock in a layer.

- **The level measurement is a parameter, not a module attribute**
  (`AudioSourceSignal(audio, turntable, source, trace=..., measure=...)`,
  defaulted in `build_signal`). The whole example-replay mechanism is an
  example's recorded level trace standing in for that one call, and it should
  not rest on a name staying patchable.

- **`run_out` is reached directly from `playing`**, not via a second `silence`:
  a quiet stretch is an inter-track gap mid-side but the run-out on the last
  track, distinguished by the playhead's `at_end_of_side` signal plus residual
  surface noise above the adaptive noise floor. Quiet playing is distinguished
  from gap/run-out groove noise by the rolling density of blocks above
  `max_groove_noise_dbfs`. The album session holds a run-out event until it
  persists ~12 s, because a quiet fade can blip into run-out and back.

- **Identify once per track, then track locally:** Now Spinning calls the
  identifier once `playing` is confirmed, deferred `clip_s` so the ring buffer
  holds music rather than the needle drop, retried up to `max_attempts`, then
  re-emits the `playing` webhook with the track context. The call is
  **submit/apply, never inline** (`analyze/identify_scheduler.py`'s `poll` and
  the album session's `_apply_identify`). A synchronous POST stopped the loop
  measuring audio, and a stall as long as an inter-track gap made that gap
  vanish: no silence, no resume, no boundary, no webhook. The clip goes out in
  one step and the answer is evaluated in a later one, on the loop, where
  `_accept`, `_settle_seed` and `journal.identified` belong. **The seed is
  anchored to `captured_at`, never to the moment the answer arrived**: the
  identifier measures its play offset against the clip it was sent. Anchoring to
  the reply slides every track start later by the whole round trip, and drags
  the playhead, `at_end_of_side`, the overrun check and every observed duration
  with it. A gap landing on an in-flight identify cancels it, because the clip
  is from before the gap and cannot be seeded into a side that has moved on. The
  existing resume path re-schedules on the attempts left under `max_attempts`,
  and the cancelled call counts as one: it went out either way. Otherwise a
  quiet track flapping in and out of silence would cancel and re-schedule
  forever, spending an identifier call per flap without reaching the cap that
  bounds those calls. The `analyze/playhead.py` playhead advances side/track
  from the Discogs tracklist between identifications to keep API usage low. A
  resume past 95% of the expected duration advances locally, before 50% is the
  same track, and the ambiguous band between asks the identifier to arbitrate
  (`ResumeVerdict.VERIFY`, once per track against a published duration, and at
  every such resume against a seeded one). Near a track's expected end the
  turntable also arms a looser gap rule based on rolling music density, for the
  short or noisy gaps the strict rules miss. A playhead overrunning the track's
  duration with no gap detected (a segue) triggers one re-identify per track
  (`max_overrun_s`). Don't add per-block or periodic re-identification.

- **The fuzzy match is on the title; the artist only ranks the titles that clear
  it** (`collection/collection.py`). A record's two credits disagree constantly:
  Discogs credits a soundtrack to its composer and the identifier credits each
  cue to the singers on it. Averaging the two both admitted a title naming no
  track on the tracklist, on the strength of an exact composer credit, and
  rejected an exact title at confidence 100 whose performers the release does
  not name — the same side of the same record, both ways.

- **A match is every reading it could be, and the playhead narrows them**
  (`collection/matching.py`'s `Reading`, `analyze/playhead.py`). One recording
  pressed on two records that are both in the collection gives the collection
  nothing to choose with, and the identifier cannot help: it names recordings,
  not pressings. So `match` answers with one reading per release, likeliest
  first, and the playhead holds them until a track only one of them has settles
  it. The search's answer is a `tuple[Reading, ...]`, which is empty where
  nothing matched, and `Readings.of` turns one into a `Readings` at the two
  places that check: the resolver and `accept`. Everything from there to the
  seed holds a `Readings` and reads its `likeliest` without asking, rather than
  indexing a tuple on the strength of a check made somewhere upstream. **One
  reading per release, never two of one record**: a title variant is scored
  against its base title on purpose, so a record with the studio takes on one
  side and the live takes on the other ties every track with its twin, and
  holding those apart leaves it permanently undecided with nothing able to
  decide it. **The readings share one anchor**, because one identification seeds
  them all at one moment and none of them advances while more than one survives,
  so a `_Reading` is a record and a track and nothing that could drift from its
  siblings. The anchor and the readings are one value (`_Anchored`), holding the
  likeliest apart from the rest, so nothing playing is one state rather than a
  start time left over from a record that is no longer on. Above the playhead
  nothing learns a record was ever in doubt: every query answers as the
  likeliest reading, except `at_end_of_side` and `at_end_of_record`, which
  answer only where every reading agrees, because a wrong answer there cuts a
  side off mid-play. Two rules follow. An unsettled resume is never advanced
  locally — it asks for an identification, because advancing reads a tracklist
  and which one is the question — and it gives up after
  `_MAX_UNSETTLED_BOUNDARIES`, or two releases sharing several titles would
  spend an identify call at every boundary left in the side. And `settled` is
  what says whether anything may be written down against the reading.

- **Weak acceptance must be reachable from the playhead**
  (`analyze/acceptance.py`): `min_confidence_in_collection` lets a match below
  the full bar through on the strength of owning the record, but that only
  confirms the release. Picking the wrong track of the right release is the
  common failure on albums whose tracks share material. So a match below the
  full `min_confidence` is accepted only onto the tracked track or the next one.
  Otherwise it is dropped and the local playhead stands. Keep the constraint on
  weak acceptance only, so a confident match can still indicate that the needle
  moved.

- **Missing Discogs durations are seeded from the identifier** (`playhead.seed`
  adopts `identification.duration_ms`, scoped to the current `NowPlaying`): some
  releases list no durations, and that would otherwise disarm the verify bands,
  near-end gap rule, and overrun check. A local advance into a still
  duration-less track spends its one identify immediately. A seeded duration
  arms the timing model and proves nothing, because the identifier may have
  matched a different edit (`playhead.TrackDuration.proven`): it never advances
  the playhead locally, a resume past its expected end holds both events and
  lets the identifier arbitrate, and a verify already spent on the track stands
  only against a published duration, since a resume the seeded one places
  mid-track may be the boundary. One session lost two minutes of "Start A Fire"
  to a medley the identifier ranked first, because the verify spent finding the
  track had been honored against the medley's length. So a medley is never
  seeded either (`Reading.medley_part`): the grammar lets an identification
  naming "A / B" match the track "A", which is right about the record and wrong
  about the length, and among identifications that tie the resolver ranks the
  one naming the track whole above the one naming a medley of it. The reading
  records which part matched, because the play offset is measured from the
  recording the identifier named: a first part starts where the medley does, and
  a later one the earlier parts' length into it, so a seed on a later part
  records no `fingerprint_id`, never advances locally and holds no verify,
  whatever the tracklist publishes. One session matched "One Summer's Day
  (Japanese Version / from 'Spirited Away')" as a medley of a track named for
  the work, so a slash inside parentheses splits nothing.

- **Observed durations are measured and cached** (`collection/durations.py`,
  `durations_cache.json`): a fingerprint-anchored track start to where the
  track's music stopped, handed to the collection when a boundary confirms. The
  end anchor is the next track's own anchored start where a fingerprint found
  it, and the quiet that ended the track where the playhead advanced across a
  gap. Neither is the resume, because the silence between two tracks is on
  neither of them and every observed duration ran seconds long while it was. A
  span closing on any track but the following one is discarded, since the tracks
  skipped over played unmeasured inside it. So is one closing on an anchor more
  than an offset's noise before the quiet that ended the track, and the next
  track's span starts unanchored: the level trace shows the track still playing
  then, so the offset was measured on an edit with a longer intro, and one
  session cached a 93 s track at 73 s that way. That quiet is the first since
  the track's span began that no resume settled as a rest inside it
  (`AlbumSession._note_quiet`), never merely the latest: a rest inside the next
  track closes a quiet window too, and measuring against it discarded correct
  spans and left the new one unanchored. Sides' last tracks are excluded,
  because run-out anchors under-measure fades. Cached medians fill duration-less
  tracklists on the next play as trusted durations. Where Discogs lists a
  duration it stays authoritative, and `durations-report` prints what to fix on
  Discogs. **A tracklist still blank borrows its lengths from a pressing filed
  on MusicBrainz** (`collection/works.py`'s `lengths_of`), because a third of
  this collection's tracks list no Discogs duration and every timing rule is
  disarmed on them until a play has been measured. A pressing lends its lengths
  only where it lists as many tracks as ours and every title agrees in order,
  vinyl fetched first because a vinyl edit runs shorter than a CD's, and no more
  than a few pressings per release. A side's last track is never lent a length:
  another edit's length there decides where the side ends, and the last-of-side
  span is never observed, so nothing measured on this pressing would correct it.
  The overlay order is Discogs, then observed, then learned, so what was
  measured on this pressing outranks what another pressing lists. **A learned
  duration is trusted as a seeded one is** (`Track.duration_learned`,
  `playhead.DurationSource.LEARNED`): it arms the timing model and proves
  nothing, because the pressing that lent it may be another edit. Run as if
  proven, the examples showed both faces: a matching edit put every boundary
  within seconds of the truth at the gap, and a differing one advanced a track
  ten seconds early on a rest and reported another 87 s late. Unproven, a resume
  past its end asks the identifier, which costs the call the advance would have
  saved and never the anchor. The identifier's own length displaces a learned
  one on the track it fingerprinted, because it measured the recording on the
  platter and the pressing filed elsewhere is another object: run the other way,
  a learned 259 s stood in for a measured 181 s, the near-end gap rule never
  armed, and the next track was found at the overrun. A lent length ranks no
  reading in the duration tie-break, for the same reason, and the seed reports
  the identifier's length displacing one to the sinks, which were told the other
  pressing's.

- **A cover is accepted on the title alone only where the title names one
  artist's work** (`collection/works.py`, `analyze/acceptance.py`). A match
  below `min_confidence` must have its credit agree, because "Money" by The
  Doors must not seed "Money" by I Fight Dragons. A cover fails that rule the
  same way: the identifier credits the pianist and Discogs credits the composer.
  What separates the two is whether the title names one work, which the
  collection cannot tell (every title is unique in a collection of fifty) and
  MusicBrainz can: it files works, with their composers and their names in every
  language. So `[musicbrainz]` learns, per credit and title, whether every work
  filed under the title is credited to the track's artist
  (`WorkFacts.unambiguous`), and acceptance sets the credit bar aside only for
  an exact and whole match onto such a title, and holds that match to the
  in-collection confidence bar whichever form of the title found it, because a
  name that is one artist's work admits one work however it was derived. Four
  rules follow. **The lookup is on the collection's title, never the
  identification's**, so a title in another script costs no translation and the
  answer is one per track rather than one per answer. The work's other names
  come back with it, and a track is found by any of them that is the artist's
  alone (`Reading.found_as`), so an identification naming the piece in Japanese
  lands on the track listed in English. **A name answers for itself**: an other
  name is shared with whatever else is filed under it (Hosono's image song is
  also titled 風の谷のナウシカ), so each is searched for in turn, the first few of a
  work filed under dozens, and a shared name finds no track, because a shared
  name is a common word and would admit whatever else carries it. **A search the
  service could not complete is ambiguous** (`WorkSearch.complete`): a title
  with more works like it than a page holds is a common one, and the page served
  is not every work of that name. **A credit in another script matches through
  the collection artist's other names**, looked up once per credit per pass,
  because MusicBrainz files Hisaishi as 久石譲 and Discogs as Joe Hisaishi. The
  lookup is of the collection's artist, never of each filed composer, so a title
  shared by a hundred works costs the one search rather than a lookup per
  composer, and a filed name agrees only where it equals one of the artist's
  names whole, so a surname filed as an alias stands for no namesake. And **what
  a pass learns reaches the tracklists when the pass ends**, as what an
  additions fetch finds does, so a record bought this afternoon is matched by
  its works this afternoon: the pass runs at start and after each fetch, one
  request a second under the service's own limit, and records each answer as it
  comes. A title that fails on its own is skipped and journaled, so one odd
  title never stops the rest, and a pass the service stopped runs again after
  the interval a failed fetch waits. The service requires a User-Agent that
  names the caller and answers 503 past the limit, often on the first request
  after a pause, so the client waits a refusal out with each wait doubling the
  last. Non-commercial use is free.

- **There is one collection interface, and everything upstream depends only on
  it** (`collection/collection.py`). `Collection` is an ABC over two
  implementations: `InMemoryCollection`, a list of releases and nothing else,
  and `LiveCollection` (`collection/live.py`), what a running process reads.
  `collection.build_collection` is the only place that knows which is which, so
  `AlbumSession` takes one collection rather than a collection, a duration cache
  and a fetcher, and nothing downstream carries an `is None` branch. The fetch
  and the observed durations are one class rather than collections wrapped
  around each other, because three things about their order had to be got right
  and none of them was visible from a call site. `LiveCollection` holds the
  fetched view, the overlaid view built from it, and the generation that ties
  them together. **Nothing outside an implementation replaces `releases`**; a
  collection whose membership changed says so by moving `generation`, which is
  what an unmatched identification waits on. **The overlay is inside matching,
  not applied to the match**, because `_break_tie` ranks by how close a track's
  duration sits to the identifier's recording length, so patching a match
  afterwards silently picks a different track. **The overlay is rebuilt when the
  fetch replaces the list and at no other time**, so an observation reaches the
  tracklists at the next fetch pass rather than mid-side, where a duration
  measured under the record now playing would arm `near_track_end`,
  `at_end_of_side` and the overrun check beneath it. And **what is written back
  to the collection cache is the fetched view**, never the overlaid one; a
  measured duration cached there returns on the next startup looking like one
  Discogs published, and the report whose job is spotting that disagreement
  calls it agreement. `build_report` takes an `AsPublished` — a type only a
  Discogs fetch produces — so it cannot be handed the overlaid view. A replay is
  given no `ReleaseSource`, because it is offline and its collection is whatever
  the example fixed.

- **A held event is stamped where it happens, not where it goes out**
  (`analyze/playback_reporter.py`'s `StampedTransition`). A gap is reported once
  a resume settles it, which is seconds to half a minute later, and by then the
  playhead has advanced across the resume and a record that ended has been
  forgotten. So `reporter.stamp` stamps the transition with the time-base
  moment, the calendar instant and the two answers only the tracklist can give,
  and `reporter.emit` takes that object alone and reads the playhead at the
  stamped moment. A sink dates a track's start from `occurred_at` and the offset
  together, so the two must be of one moment, and a resume held through an
  arbitration would otherwise report its start early by the whole hold. Don't
  add a back-dating parameter to `emit`; put the answer on the
  `StampedTransition`.

- **Offloaded work is stamped once, in one place** (`offload.py`). `Offloaded`
  holds a task and the session generation it left under, and `take` answers
  `Answered`, `Stale`, `Failed` or `Dropped`. Staleness is journaled there
  because the rule is the same wherever work is offloaded. What a failure is
  worth is not: an identify call that raised is an identifier that could not be
  reached, and a second look that raised costs one record its name.

- **A scoped lifetime is entered, not started** (`__aenter__`/`__aexit__`,
  joined by `__main__`'s `AsyncExitStack`). `stop()` is a coroutine and Python
  has no async destructor, so a worker started in `__init__` would still need
  releasing by hand — the asymmetric half of RAII. Construction stays loop-free,
  which is what lets a test build one with no loop running. A `Collection`, a
  `Process`, an `AlbumSession`, a `PlaybackReporter`, an `EventDispatcher` and a
  `WavWriter` are all entered, because each is acquired and released in one
  scope by one caller and every release has to survive the error path. What
  stays a method pair is what fails one of those: an `AudioSource` is started
  through three forwarding layers and released by none of them, an `EventSink`'s
  release takes a grace period `__aexit__` cannot carry, and a `Panel` has a
  deliberate don't-close path when a refresh outlives its grace. `aclose()`
  alone — an `Identifier`, an `IdentifyScheduler`, a `WorkSource` — is release
  without acquisition. Two rules follow for a collection. A replay builds **no**
  fetch layer (`_kept_current`), because entering one reaches
  `fetch_new_releases` and a replay is offline. And `request_additions()`
  answers with the generation to wait past, or `None` when nothing will come of
  the request, because a bare yes is a promise an implementation can make
  without being able to keep it: a caller told yes holds an identification, and
  journals that it is holding it, for a fetch nobody makes. Nothing is running,
  nothing is promised.

- **A JSON cache is written through `files.write_json`**, never
  `Path.write_text`: the Pi loses power when its plug is pulled, and a
  truncate-then-write leaves half a file behind. Both caches recover from that
  only by discarding it, at the cost of a whole collection fetch or every
  duration ever observed. `write_json` writes beside the target, fsyncs, and
  renames over it, so the file is only ever the old contents or the new. Any new
  state a process keeps across restarts goes out the same way.

- **An unrecognized record triggers a collection fetch** (`collection/live.py`):
  a full fetch costs one request per release, so the TTL pass answers "did
  anything change" but is too slow to answer "is this a record I bought this
  afternoon". A confident identification that no release fuzzy-matches triggers
  a targeted pass instead (the collection listing sorted newest-first, one
  request plus one per new record). The album session holds the identification,
  re-matching it when `Collection.generation` moves rather than spending another
  identifier call. The targeted pass is additive only. Removals wait for the
  TTL. Keep the full pass on the TTL, because only it pulls Discogs metadata
  edits (a corrected duration) through. `SIGHUP` forces one on demand.

- **The collection fetch keeps only vinyl** (`_is_vinyl`): a CD entry of the
  same album ties the fuzzy match, and its tracklist is sideless and often
  duration-less, so the timing model lacks the sides and durations it depends
  on.

- **What a partial refresh may be asked for is a `Strip`** (`eink/panel.py`):
  full-width rows, containing black and white alone, whose ink only ever grows.
  Those are the physics below, and stating them in the type is what keeps the
  five places that draw, flatten, compare and address the thing from each
  re-deriving them. Rotation is a `RotatedPanel` around the panel — including
  that a quarter turn puts the strip on its side and so draws in full — and
  everything above it works in the orientation someone reads the panel in.

- **The panel's two waveforms encode ink differently.** Under the bilevel
  waveform the "new" RAM bank alone is the image and a set bit is paper; under
  4-gray the `(0x24, 0x26)` pair is a two-bit level with the opposite polarity
  (white `(0,0)`, black `(1,1)`). Black and white land on matching bits, so a
  strictly bilevel region is preserved inside a gray frame, and the progress
  strip can still be partial-refreshed. **A partial update drives the whole
  panel, not the rows `_address_strip` addresses**: the RAM window only
  determines where written bytes land. The rest of the screen is undisturbed
  because both banks already match there, holding each pixel at what it already
  shows. So after a gray frame `_render_gray` rewrites the whole frame,
  flattened to one bit in the bilevel polarity, into both banks (RAM only, no
  update). Resyncing only the strip leaves paper at `(0,0)`, which the bilevel
  waveform treats as black-holding-black and drives dark, so the picture turns
  into its own negative as the bar ticks. Don't let a midtone into the strip.
  That is why the strip contains the bar alone, and why the running time is
  above it rather than beside it: rectangles lose nothing to one-bit rendering,
  but a numeral does. Don't narrow that resync back to the strip either. The
  resync alone isn't enough, though, because flattening makes every gray count
  as unchanged and the stock LUT still drives an unchanged pixel.
  `Lut_Partial`'s five ten-byte rows are the per-transition waveforms. The held
  rows 0 (black→black, `0x15`) and 3 (white→white, `0x08`) apply drive, enough
  to take a held midtone the rest of the way to its pole on the first tick. So
  `_holding_lut` zeroes those two rows and `_render_gray` loads it after
  `init_Part`. Row 2 (white→black) is the bar's own growth and must stay. The
  bilevel path keeps the stock waveform, where that drive is invisible and helps
  hold a black solid. Waveshare's own `getbuffer_4Gray`/`display_4Gray` are
  unused: the first collapses two levels into one, and the second sends 163,200
  single-byte SPI writes.

- **The panel's inactive margin is driven separately from the image**, by the
  Border Waveform Control register, and every one of the driver's inits leaves
  it somewhere other than white. The bilevel init follows the black→white row,
  so the margin flashes on each full frame. The 4-gray init follows black→black,
  leaving it solid. `init_Part` holds VCOM, so it drifts across a run of
  partials. `_white_border` pins it to a fixed VSL (the pole the waveform's
  white-holding row drives to) and follows every init but the closing flush's. A
  pinned margin is held rather than driven, which is what a frame beside it
  requires everywhere else and what would leave it black there: `_flush`'s are
  the only black frames the panel is given, and nothing after them drives the
  margin back to paper. So the flush keeps the bilevel init's own black→white
  row, whose flash ends where the screen does.

- **Sleeping the panel shuts the bus down, and only `_wake_bus` restores it.**
  The driver's `sleep()` ends in `epdconfig.module_exit()`, which closes the SPI
  device and cuts the module's power pin. Only `module_init()` opens either, and
  it runs once, in `EPD.__init__`. A later `init()` does not reopen it, so a
  woken panel requires an explicit `module_init()`. Parking the chip select
  causes a second failure: `pinctrl set 8 op dl` makes it an ordinary output,
  and the SPI controller cannot assert a pin it no longer owns. So waking
  restores it to its alt function (`a0`) rather than driving it to an idle high.
  Each failure appears on the first command after an idle sleep: the bus is a
  closed descriptor, and the mux leaves the panel receiving nothing. So keep
  every panel entry point going through `_wake_bus` first.

- **Type is shaped, and shaping requires fribidi** (`typeset.font`): the bundled
  serif faces store their kerning in `GPOS`, which only Pillow's Raqm layout
  reads. Without it the same string measures wider, and wraps, steps down a
  size, or elides where it otherwise wouldn't. That is a layout difference, not
  a rasterization one, and far past the goldens' tolerance. Pillow compiles Raqm
  in but loads fribidi at runtime and falls back silently, so the layout engine
  is pinned to `RAQM` rather than left to what a machine happens to have.
  Without fribidi the image snapshot tests error out, and a process journals
  `eink.unshaped_text` rather than drawing something no golden shows. Linux
  packages it as `libfribidi0` and resolves the leaf name through `ld.so`. macOS
  searches `/usr/local/lib` and `/usr/lib` alone, and strips `DYLD_*` from a
  script started through a protected interpreter, so a variable exported by the
  caller never reaches pytest. **Run the goldens through `scripts/test`**, which
  searches the Homebrew and nix locations and exports the path itself, `uv`
  being unprotected. `FRIBIDI_LIB_DIR` names the directory where that search
  comes up empty. Don't restore a `DYLD_*` export in CI or in a wrapper: it is
  dropped at the next `#!/usr/bin/env` shebang, and looks exactly like fribidi
  being absent.

- **An example is a journal.** `examples/*/data.jsonl` holds the same entries a
  live process writes, plus the `truth.*` ones for what was playing. A journal
  can't record that, since it holds what the pipeline concluded. An example uses
  the session's own measurement wherever there is one: a track the identifier
  identified is timed by its fingerprint (`clip_start_t` plus the identifier's
  `sample_end_time_offset_ms` less its `play_offset_ms`), a track the identifier
  didn't identify is timed by the level trace's music onset after the gap before
  it, and only a track with neither is extrapolated from durations. Reading the
  offset against the response's own `t` instead stretches every start by the
  identifier's round trip. `truth.identification` contains every answer the
  identifier gave (confidence, album, title, or no match), so a replay is
  answered as the session was answered rather than by an invented confident
  match. Only a track the session never asked about gets one. Re-exporting is
  safe: the identifier's own measurement may overwrite anything, but a start
  derived any other way never overwrites a reviewed one. The replay ignores the
  config on an example's `process.started` and uses current `Config()` defaults,
  or a threshold change would stop showing up as an `expected.json` diff.

- **`docs/state-machine.md` mirrors the detection code.** When changing
  transition rules in `analyze/turntable.py`, block classification in
  `analyze/audio_signal.py`, resume/identify behavior in
  `analyze/album_session.py`, `analyze/playhead.py` or
  `analyze/identify_scheduler.py`, match acceptance in `analyze/acceptance.py`,
  or their config keys, update the diagrams and tables there in the same change.

- Targets Python ≥3.11 (uses `StrEnum`, `datetime.UTC`, stdlib `tomllib`).
