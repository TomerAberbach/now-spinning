# The session journal

Every run writes a JSONL journal: one line per thing that happened, on the
same time base as the audio. It is the primary record of a session. The
terminal log is a rendering of it — every log line you see is one journal
record formatted for a human, and nothing is logged that isn't journaled.

Two problems motivated it. Field debugging: a session that misbehaved on the
Pi left only unstructured log text on a clock unrelated to the recording, so
"why was B2 missed" could only be answered by re-running and hoping. And
fixture-making: `examples/` track starts were *inferred* offline by aligning
detected gaps against Discogs durations, then hand-corrected, while ACR's real
behavior had to be re-scripted by hand. The journal records what actually
happened instead, and the examples are now journals themselves.

## Format

JSONL, append-only, one record per line, flat:

```json
{"seq":412,"t":37.4,"kind":"identify.accepted","release_id":1234567,"position":"A1","title":"Mama Bling","artist":"Sault","score":95,"play_offset_ms":11380}
```

Three reserved keys on every record; everything else is that kind's payload.

- **`t`** — seconds since the session epoch, from the monotonic clock. This is
  the audio's time base: `t` is directly a position in the recorded WAV.
- **`seq`** — strictly increasing across the session. Records can share a `t`,
  and writers on several threads interleave, so `seq` is the total order.
- **`kind`** — dotted namespace (`identify.*`, `gap.*`, `tracker.*`).

`t` is deliberately not wall clock. A Pi has no battery-backed clock, and
`_warn_if_clock_is_unset` exists because it boots with whatever fake-hwclock
restored — a journal keyed on wall time would be unreadable from exactly the
sessions most worth debugging. Wall clock appears in two places only:
`started_at` on `session.started`, and `at` on transition and event records,
because that is the timestamp the webhook sends and it is a different clock
from the timing math (see CLAUDE.md).

### Reading one

Records sort by `seq`. Unknown kinds must be skipped, not treated as an
error: the schema grows, and an old reader should still get what it
understands out of a new journal. `session.started` carries `schema`, an
integer bumped only on a breaking change to an existing kind — adding a kind
or an optional field is not breaking.

## Message style

A record's `message()` is its terminal rendering. They follow one shape so a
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

## Levels

Level records are batched one per second — ten 100 ms blocks per record:

```json
{"seq":88,"t":8.0,"kind":"levels","block_ms":100,"dbfs":[-52.3,...],"floor":-83.1,"state":"playing"}
```

The dBFS array is per block, so the trace is complete; the noise floor and
state are sampled once per record, at its last block, because both move far
slower than a block. One second is also the cadence at which the level line
was already logged, so the terminal output is unchanged.

It is also what lets a journal-only session become a test example; see below.

## What is always on, and what is not

**The journal is always on.** It costs roughly 350 KB for a full session
against the ~400 MB of a WAV, and its value is being there for the session
you did not plan to debug. `[journal] keep_sessions` bounds the directory by
deleting the oldest journals at startup.

**The WAV stays opt-in**, on `--record`, unchanged. Audio is only needed to
work on the layer below the journal: changing how levels are measured (band
edges, block size, a new feature to separate groove noise from quiet music),
or changing what gets sent to ACR (`sample_s`, `ring_s`, the retry clip).
Everything downstream of levels and ACR responses — machine, tracker,
orchestrator, sinks — the journal covers on its own.

When both exist, `recording.first_block` carries the `t` of the recorder's
first captured block. The recorder starts before the analysis loop, so the
WAV's sample 0 is not `t=0`; align with that record rather than assuming a
zero offset.

## Record kinds

### Session

| kind | level | payload |
| --- | --- | --- |
| `session.started` | info | `schema`, `version`, `started_at`, `config` (secrets omitted), `wav` |
| `session.running` | info | `state` |
| `session.stopped` | info | `reason` |
| `session.signal` | info | `signum`, `action` |
| `clock.unset` | warning | `now`, `config_written_at` |
| `recording.started` / `recording.stopped` | info | `path` |
| `recording.first_block` | debug | `path` |
| `collection.loaded` | info | `releases` |
| `source.exhausted` | info | — |
| `audio.stalled` | error | `detail` |
| `audio.overruns` | warning | `total`, `since_last` |

### Levels and state

| kind | level | payload |
| --- | --- | --- |
| `levels` | debug | `block_ms`, `dbfs[]`, `floor`, `state` |
| `state.transition` | debug | `prev`, `next`, `at`, `level`, `floor` |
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
| `identify.cooling_off` | debug | `remaining_s` |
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
raw body: it is small, and it carries fields the parser ignores today.

### Tracker and durations

| kind | level | payload |
| --- | --- | --- |
| `tracker.seeded` | debug | `release_id`, `position`, `title`, `started_at`, `duration_ms`, `duration_source` |
| `tracker.resume` | debug | `result`, `playhead_ms`, `duration_ms` |
| `tracker.overrun` | info | `position`, `title`, `playhead_ms`, `duration_ms`, `grace_s` |
| `tracker.reset` | debug | — |
| `duration.observed` | debug | `release_id`, `position`, `observed_ms` |
| `duration.cache_unwritable` / `duration.cache_writable` | warning / info | `path` |

`duration_source` is `tracklist`, `acr` (seeded from the identification) or
`none`. Which one was in force decides whether the verify bands, near-end gap
rule and overrun check were armed at all, and whether the playhead may advance
locally on them — previously unrecoverable after the fact. Cached observed
durations reach the tracklist before the tracker sees it and are trusted the
same way, so they read as `tracklist`.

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
one is matched. Which tracklist was in force decides the whole timing model,
and a Discogs edit or an observed-duration overlay changes it under sessions
that otherwise look alike — it is also everything a replay needs to run the
session again without reaching Discogs.

### Output

| kind | level | payload |
| --- | --- | --- |
| `event.dispatched` | info | `state`, `previous_state`, `at`, `now_playing` |
| `sink.failed` | error | `sink`, `phase`, `error` |
| `webhook.posted` | debug | `event`, `attempt` |
| `webhook.dropped` | warning | `event`, `attempts` |
| `webhook.unconfigured` | info | `payload` |
| `eink.unavailable` | warning | `driver` |
| `eink.render_failed` / `eink.panel_failed` | error | `error` |
| `eink.cs_unparkable` | debug | — |
| `service.notify_failed` | debug | `error` |

`event.dispatched` is what the sinks received; `state.transition` is what the
machine produced. They differ whenever a gap or run-out is held, which is
most of the interesting cases, so both are recorded.

## Secrets

The `config` snapshot on `session.started` omits the `secrets` section
entirely. `identify.request` records the clip's size and window but never the
access key, the timestamp or the HMAC signature. `tests/journal/test_journal.py`
asserts a journal written from a config carrying credentials contains none of
them.

## Test fixtures are journals

`examples/<name>/data.jsonl` is a journal — same reserved keys, same record
classes, same reader, written through the same `entry()`. Most of its records
come straight out of a session's own journal: `session.started`,
`collection.release`, `levels`. `scripts/export_example.py` reads a journal
and writes one.

The one thing a journal cannot supply is ground truth. It records what the
pipeline *believed*, and a fixture has to say what was actually playing — a
track the pipeline missed entirely leaves nothing to recover it from. That is
the `truth.*` namespace in `journal/fixture.py`, whose records subclass
`Record` like any other, so the *format* never diverges even though the
meaning does:

| kind | payload |
| --- | --- |
| `truth.track_start` | `position`, `anchor` (`fingerprint` \| `mismatch` \| `boundary` \| `extrapolated` \| `manual` \| `legacy`) |
| `truth.acr` | `position`, `title`, `album`, `duration_ms`, `score`, `matched` |

Track starts are *measured*, and the anchor says by what. A fingerprint's
`play_offset_ms` is where the needle had got to in the recording by
`sample_end_time_offset_ms` into the clip, so the track began that far before
`clip_start_t` — retries of the same track then agree to a tenth of a second.
Where ACR named nothing, the level trace does the timing instead: music rising
out of the gap before a track lands within a tenth of a second of a
fingerprint measuring the same start. Only a track with neither falls back to
running durations out, and it is marked as the guess it is.

A `truth.acr` is one answer ACR gave, in the order it gave it — its score, the
album it named, a title the tracklist doesn't have, or `matched: false`. A
replay is answered as the session was answered. See examples/readme.md for the
workflow.

## Errors

Records for a failure carry `error` (the exception's `repr`, which is what the
message shows) and `traceback` (the formatted stack, journal-only). The
terminal stays one line per record; the stack is kept where it survives the
session rather than scrolling past.

## Implementation

`record_keeper/journal/records.py` defines one frozen dataclass per kind,
each declaring its `kind`, its log `level`, and a `message()`.
`record_keeper/journal/writer.py` holds the `Journal` — it serializes the
record to the file and hands `message()` to the logger, so the two can never
drift apart.

Writes go under a lock rather than through a queue: they are small and
buffered, several threads produce them (sink workers, the collection
refresher), and a lock keeps `seq` in emission order where a queue would not.

The journal is a module-level singleton, configured once in `__main__`,
mirroring how `logging` is used everywhere in this codebase. Unconfigured, it
degrades to logging only, which is what tests and `--durations-report` get.
The clock is injected at configure time so a replay driving a virtual clock
produces coherent `t` values.

**The journal is never filtered by log level.** `-v` controls the terminal
only; a production session still journals every debug-level decision. That is
the point — those decisions are the ones you need and never had.
