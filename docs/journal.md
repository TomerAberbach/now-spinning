# The session journal

Every run writes JSONL journals: one line per thing that happened, on the
same time base as the audio, split into one file per record played (see
[Files](#files)). A journal is the primary record of a session, and the
terminal log is a rendering of it: every log line is one journal record
formatted for a human, and nothing is logged that isn't journaled.

Two problems motivated it. The first is field debugging: a session that
misbehaved on the Pi left only unstructured log text, on a clock unrelated to
the recording, so "why was B2 missed" could be answered only by re-running and
hoping. The second is fixture-making: `examples/` track starts were inferred
offline by aligning detected gaps against Discogs durations, then
hand-corrected, and ACR's behavior had to be re-scripted by hand. The journal
records what happened instead, and the examples are journals themselves now.

## Format

JSONL, append-only, one record per line, flat:

```json
{"seq":412,"t":37.4,"kind":"identify.accepted","release_id":1234567,"position":"A1","title":"Mama Bling","artist":"Sault","score":95,"play_offset_ms":11380}
```

Every record has the same reserved keys, and everything else is that kind's
payload.

- **`t`** — seconds since the run's epoch, from the monotonic clock. This is
  the audio's time base: `t` is directly a position in the recorded WAV. One
  epoch spans every file a run writes, so the second file's records start
  wherever the first left off rather than back at zero. That is what keeps
  each record's own `clip_start_t`, `clip_end_t` and the like comparable with
  the `t` beside them.
- **`seq`** — strictly increasing within a file, restarting at 1 in each.
  Records can share a `t`, and writers on several threads interleave, so
  `seq` is the total order.
- **`kind`** — dotted namespace (`identify.*`, `gap.*`, `tracker.*`).

`t` is not wall clock. A Pi has no battery-backed clock: it boots with
whatever fake-hwclock restored, which is why `_warn_if_clock_is_unset` exists.
A journal keyed on wall time would be unreadable from a session that ran
before the clock was set. Wall clock appears only in `started_at` on
`session.started` and `at` on transition and event records. That is the
timestamp the webhook sends, and a different clock from the timing math (see
CLAUDE.md).

### Reading one

Records sort by `seq`. Skip unknown kinds rather than treating them as an
error: the schema grows, and an old reader should still get what it
understands out of a new journal. `session.started` contains `schema`, an
integer bumped only on a breaking change to an existing kind. Adding a kind
or an optional field is not breaking.

## Message style

A record's `message()` is its terminal rendering. Each follows one shape so a
log is scannable:

```
Statement[; consequence] [(key=value, key=value)]
```

- Sentence case, no trailing period.
- Numbers, scores, thresholds and flags go in the trailing `(k=v, …)` group,
  never inline in the prose. Keys are lowercase snake case.
- A release or identification renders as `Artist — "Title"`; a track renders
  as `A1 "Title"`.
- `;` joins a consequence to the statement it follows from.
- Units are explicit and consistent: `dBFS` for levels, `s` for seconds,
  `ms` for milliseconds.
- Present tense for what the program is about to do, past tense for what
  happened.

So `Identified Sault — A1 "Mama Bling" (score=95, offset_ms=11380)`, not
`Identified Sault — Mama Bling (A1)`.

## Files

The service runs for months, so a journal per process is a file that only
grows: at a second of level trace apiece it passes a gigabyte inside a year,
and `max_sessions` never gets to bound a directory holding one file. A
journal per record is the useful unit anyway, because debugging starts from
the side that misbehaved.

Files are named `<timestamp>-<artist>-<title>.jsonl`. The timestamp leads so
that lexical order stays chronological, and a file whose record is not yet
known is named by the timestamp alone until the first identification renames
it.

The boundary is idle, but it cannot be drawn there. Playing side B after side
A crosses idle exactly like putting a different record on, and telling the two
apart takes an identification of what plays next. So a needle drop
holds the journal, and the identification settles where the held records land:

| what plays next | where its records go |
| --- | --- |
| the next side of the same record | the open file (`next_side`) |
| the same side again, after a needle lifted long enough to settle to idle | the open file (`same_side`) |
| the first record identified into the file | the open file (`first_record`) |
| an onset that never became music | the open file (`false_start`) |
| a different record | a new file (`different_record`) |
| a side out of order, side A after side B | a new file (`different_record`) |
| a side nothing could identify | a new file (`unidentified`) |

The reason appears on `journal.continued` or `journal.split`. Identification
says when it has given up, and that is what settles a hold as `unidentified`.
A backstop of four minutes catches a session that stops saying anything at
all, so a crash can never lose more than that.

Each file is self-describing: it opens with its own `session.started`, holding
the config snapshot and, on every file but the first, `previous`, naming the
one before it. The file being left ends with `journal.split`
naming the one taking over, so the chain reads in either direction.

`max_sessions` bounds the directory, pruned at startup and at each new file.
Unnamed journals go first: a boot that fails before the needle goes down
leaves one, and a restart loop producing dozens of them would otherwise push
every named journal out within minutes.

## Levels

Level records are batched one per second, ten 100 ms blocks per record:

```json
{"seq":88,"t":8.0,"kind":"levels","block_ms":100,"dbfs":[-52.3,...],"floor":-83.1}
```

The dBFS array is per block, so the trace is complete. The noise floor is
sampled once per record, at its last block, because it moves slower than a
block. The state is not here: it is a conclusion drawn a layer above the
measurement, and joining the `state.transition` records on `t` recovers it.

Settled quiet is the exception. A turntable spends its months quiet, and
tracing that per block costs ~12 MB a day to record that the room was silent.
So once the input has been continuously quiet for longer than any detection
rule measures quiet over, each journaled level becomes the loudest block of a
`[journal] idle_level_period_s` window: the loudest, not the mean, because the
trace exists to show what crossed a level bound, and averaging buries the needle
drop that failed to register. `block_ms` records the resolution the record was
written at (1000 rather than 100 at the default), so a reader needs nothing
else to lay its levels back on the run's time base.

The rule is the duration of quiet, never the current level. Inter-track gaps
and run-out grooves are quiet too, and they are the stretches a journal is
read for, so coarsening on the level alone would throw away the evidence gap
detection is replayed against.

Levels recorded this way are also what lets a journal-only session become a
test example. See below.

## What to leave on, and what not to

**The files are worth leaving on**, which is why `config.example.toml` ships
`[journal] enabled = true`. They cost roughly 350 KB for a record played
against the ~400 MB of a WAV, and they are there for the session nobody
planned to debug. The switch is about the files alone: records render to the
terminal either way, and `-v` decides which of them.

**The WAV stays opt-in**, on `--record`. Audio is only needed to
work on the layer below the journal: changing how levels are measured (band
edges, block size, a new feature to separate groove noise from quiet music),
or changing what gets sent to ACR (`sample_s`, `ring_s`, the retry clip).
Everything downstream of levels and ACR responses (machine, tracker,
album layer, sinks) the journal covers on its own.

When both exist, `recording.first_block` contains the `t` of the recorder's
first captured block. The recorder starts before the analysis loop, so the
WAV's sample 0 is not `t=0`. Align with that record rather than assuming a
zero offset.

## Record kinds

### Session

| kind | level | payload |
| --- | --- | --- |
| `session.started` | info | `schema`, `version`, `started_at`, `config` (secrets omitted), `wav`, `previous` |
| `session.running` | info | `state` |
| `session.stopped` | info | `reason` |
| `session.signal` | info | `signum`, `action` |
| `journal.held` | debug | — |
| `journal.continued` | debug | `reason`, `side` |
| `journal.split` | info | `path`, `reason` |
| `journal.named` | debug | `path` |
| `clock.unset` | warning | `now`, `config_written_at` |
| `recording.started` / `recording.stopped` | info | `path` |
| `recording.first_block` | debug | `path` |
| `collection.loaded` | info | `releases` |
| `source.exhausted` | info | — |
| `audio.stalled` | error | `detail` |
| `audio.overruns` | warning | `total`, `since_last` |

### Offloaded work

Nothing that takes seconds runs in the analysis loop's own step, so these
records show what happened to work that ran beside it. Grep for `loop.behind`
on a live Pi: the loop falling a block behind is the symptom that stopped the
pipeline detecting inter-track gaps, and a session with none of these records
is the evidence that it stayed gone. It is rationed to one a minute, because a
loaded Pi is behind on every block and a record per block would make the loop
later still.

| kind | level | payload |
| --- | --- | --- |
| `work.timed_out` | warning | `work`, `waited_s` |
| `work.failed` | error | `work`, `error` |
| `work.stale` | debug | `work`, `reason` |
| `loop.behind` | warning | `behind_s` |

### Levels and state

| kind | level | payload |
| --- | --- | --- |
| `levels` | debug | `block_ms`, `dbfs[]`, `floor` |
| `state.transition` | debug | `prev`, `next`, `level`, `floor` |
| `gap.held` | debug | — |
| `gap.continued` | debug | — |
| `gap.arbitrating` | debug | `resume` |
| `gap.suppressed` | debug | `resume`, `held` |
| `gap.flushed` | debug | `with_resume` |
| `runout.held` / `runout.suppressed` / `runout.confirmed` | debug | — |

### Identification

| kind | level | payload |
| --- | --- | --- |
| `identify.scheduled` | debug | `reason`, `delay_s` |
| `identify.deferred` | debug | `deferrals`, `delay_s` |
| `identify.request` | debug | `attempt`, `seconds`, `clip_start_t`, `clip_end_t`, `bytes` |
| `identify.response` | debug | `matched`, `latency_ms`, `raw` |
| `identify.no_match` | info | `attempt` |
| `identify.below_min_score` | info | `artist`, `title`, `score`, `min_score`, `in_collection` |
| `identify.no_collection_match` | info | `artist`, `title`, `score` |
| `identify.rejected_unreachable` | info | `score`, `matched`, `playhead` |
| `identify.accepted_low_score` | info | `score`, `position` |
| `identify.accepted` | info | `release_id`, `artist`, `position`, `title`, `score`, `play_offset_ms` |
| `identify.gave_up` | warning | `attempts` |
| `identify.refused` | warning | `code`, `detail`, `cool_off_s` |

`identify.request` records the clip's start and end as `t`, so the exact
audio ACR was given can be cut out of the WAV. `identify.response` keeps the
raw body: it is small, and it contains fields the parser ignores today.

### Tracker and durations

| kind | level | payload |
| --- | --- | --- |
| `tracker.seeded` | debug | `release_id`, `position`, `title`, `started_at`, `duration_ms`, `duration_source` |
| `tracker.resume` | debug | `result`, `playhead_ms`, `duration_ms` |
| `tracker.overrun` | info | `position`, `title`, `playhead_ms`, `duration_ms`, `overrun_s` |
| `tracker.reset` | debug | — |
| `duration.observed` | debug | `release_id`, `position`, `observed_ms` |
| `duration.cache_unwritable` / `duration.cache_writable` | warning / info | `path` |

`duration_source` is `tracklist`, `fingerprint` (seeded from the
identification) or
`none`. Which one was in force decides whether the verify bands, near-end gap
rule and overrun check were armed, and whether the playhead may advance
locally on them. Cached observed durations reach the tracklist before the
tracker reads it and are trusted the same way, so they read as `tracklist`.

### Collection

| kind | level | payload |
| --- | --- | --- |
| `collection.release` | debug | `discogs_id`, `artist`, `title`, `tracklist[]`, `cover_image` |
| `collection.refreshed` | info | `releases` |
| `collection.refresh_failed` | warning | `error` |
| `collection.additions` | info | `added`, `releases[]` |
| `collection.no_additions` | info | — |
| `collection.additions_failed` | warning | `error` |
| `collection.awaiting_new` | info | `artist`, `title` |
| `collection.cache_unwritable` | warning | `path`, `error` |
| `collection.cache_stale` | warning | `releases`, `error` |

`collection.release` is written once per release per session, the first time
one is matched. Which tracklist was in force decides the timing model,
and a Discogs edit or an observed-duration overlay changes it under sessions
that otherwise look alike. It is also everything a replay needs to run the
session again without reaching Discogs.

### Output

| kind | level | payload |
| --- | --- | --- |
| `event.dispatched` | info | `event`, `at`, `track_position`, `track_title` |
| `sink.failed` | error | `sink`, `phase`, `error` |
| `webhook.posted` | debug | `event`, `attempt` |
| `webhook.dropped` | warning | `event`, `attempts` |
| `eink.unavailable` | warning | `driver` |
| `eink.render_failed` / `eink.panel_failed` | error | `error` |
| `eink.cs_unparkable` | debug | — |
| `eink.close_skipped` | warning | `waited_s` |
| `service.notify_failed` | debug | `error` |

`event.dispatched` is what the sinks received; `state.transition` is what the
machine produced. They differ whenever a gap or run-out is held, so both are
recorded.

## Secrets

The `config` snapshot on `session.started` omits the `secrets` section.
`identify.request` records the clip's size and window but never the
access key, the timestamp or the HMAC signature. `tests/journal/test_journal.py`
asserts a journal written from a config that includes credentials contains
none of them.

## Test fixtures are journals

`examples/<name>/data.jsonl` is a journal: same reserved keys, same record
classes, same reader, written through the same `entry()`. Most of its records
come straight out of a session's own journal: `session.started`,
`collection.release`, `levels`. `scripts/export_example.py` reads a journal
and writes one. Since a journal already holds one record played, the file to
export is the one named for that record. The export shifts `t` so the level
trace starts at zero, because a file opened hours into a run does not start
there, and lays coarse idle levels back out at the trace's own resolution.
`fixture.load` does the same.

A journal cannot supply ground truth: it records what the pipeline believed,
and a fixture records what was playing. A track the pipeline missed leaves
nothing in the journal to recover it from. That is the `truth.*` namespace in
`journal/fixture.py`, whose records subclass `Record` like any other, so the
format never diverges even though the meaning does:

| kind | payload |
| --- | --- |
| `truth.track_start` | `position`, `anchor` (`fingerprint` \| `mismatch` \| `boundary` \| `extrapolated` \| `manual` \| `legacy`) |
| `truth.identification` | `position`, `title`, `album`, `duration_ms`, `score`, `matched` |

Track starts are measured, and the anchor records how. A fingerprint's
`play_offset_ms` is where the needle had got to in the recording by
`sample_end_time_offset_ms` into the clip, so the track began that far before
`clip_start_t`. Retries of the same track then agree to a tenth of a second.
Where nothing was named, the level trace does the timing instead: music rising
out of the gap before a track lands within a tenth of a second of a
fingerprint measuring the same start. Only a track with neither falls back to
running durations out, and it is marked as the guess it is.

A `truth.identification` is one answer the identifier gave, in the order it
gave it: its score, the album it named, a title the tracklist doesn't have, or
`matched: false`. A
replay is answered as the session was answered. See examples/readme.md for the
workflow.

## Errors

Records for a failure contain `error` (the exception's `repr`, which is what
the message shows) and `traceback` (the formatted stack, journal-only). The
terminal stays one line per record, and the stack is kept in the journal
rather than scrolling past.

## Implementation

`record_keeper/journal/records.py` defines one frozen dataclass per kind,
each declaring its `kind`, its log `level`, and a `message()`. All of them, in
one file, on purpose: the whole schema is then surveyable at once, and the
house-style tests can find every record by walking the module. The cost is
that adding a feature usually edits this package too, which is accepted — what
is not accepted is the package knowing anything about the features. It imports
nothing of ours but itself, and a boundary that would need a `Release` takes
scalars instead.
`record_keeper/journal/writer.py` holds the `Journal`, which serializes the
record to the file and hands `message()` to the logger, so the two can never
disagree.

Writes go under a lock rather than through a queue: they are small and
buffered, several threads produce them (sink workers, the collection
collection's refresh worker), and a lock keeps `seq` in emission order where a
queue would not.

`record_keeper/journal/segments.py` decides which file each record belongs
in, and drives the `hold`/`commit`/`rotate`/`rename` of a `Journal` it is
handed to put it there. It owns the names and the pruning too, so a `Journal`
is only ever told which file to write. Holding is what the split rule costs.
The alternative is journaling to a file a later record may prove to be the
wrong one, and that cannot be taken back.

`record_keeper/journal/__init__.py` composes the two and is the whole of what
a caller sees. Records go through `journal.write`, and the three moments the
boundaries are drawn from arrive the same way: `journal.playback_began` at a
needle leaving idle, `journal.identified` at an identification landing (as a
`NamedRecord` — the release id, artist, title and side a journal needs, not a
`Release`, so the package everything imports depends on no feature package),
`journal.unidentified` when identification gives up, `journal.playback_ended`
at playback settling back to idle, plus `journal.poll` as the backstop. So the
analysis layers announce what happened and carry no journal of their own, and
how the files open, hold and rotate stays inside the two modules below —
`configure` and `start` hand nothing back, so `hold`, `commit` and `rotate`
are not one call away from a caller. What a caller may ask is
`journal.path()`.
`journal.write_once` is the same write bounded to one per file, for a record
whose file is what makes it worth repeating (the tracklist in force). A
record parked by a hold carries its key into whichever file it lands in, so
that file never takes it twice.

The journal is a module-level singleton, installed once in `__main__`,
mirroring how `logging` is used everywhere in this codebase: `journal.start`
for a run that writes files, `journal.configure` for one that renders to the
terminal alone, which is what tests and `--durations-report` get. The clock is
injected there so a replay driving a virtual clock produces coherent `t`
values.

**The journal is never filtered by log level**, which is what it exists for.
`-v` controls the terminal only, while a production session still journals
every debug-level decision.
