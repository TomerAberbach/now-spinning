# The journal

Every process writes JSONL journals: one line per thing that happened, on the
same time base as the audio, split into one file per record played (see
[Files](#files)). A journal is the primary account of an album session, and the
terminal log is a rendering of it: every log line is one journal entry formatted
for a human. Everything logged is journaled.

Two problems motivated it. The first is field debugging: a session that
misbehaved on the Pi left only unstructured log text, on a clock unrelated to
the recording, so "why was B2 missed" could be answered only by re-running and
hoping. The second is example-making: `examples/` track starts were inferred
offline by aligning detected gaps against Discogs durations, then
hand-corrected, and the identifier's behavior had to be re-scripted by hand. The
journal records what happened instead, and the examples are journals themselves
now.

## Format

JSONL, append-only, one entry per line, flat:

```json
{"seq":412,"t":37.4,"kind":"identify.accepted","release_id":1234567,"position":"A1","title":"Mama Bling","artist":"Sault","confidence":95,"play_offset_ms":11380,"sample_end_ms":10460}
```

Every entry has the same reserved keys, and everything else is that kind's
payload.

- **`t`** — seconds since the process's origin, from the monotonic clock. This
  is the audio's time base: `t` is directly a position in the recorded WAV. One
  origin spans every file a process writes, so the second file's entries start
  wherever the first left off rather than back at zero. That is what keeps each
  entry's own `clip_start_t`, `clip_end_t` and the like comparable with the `t`
  beside them.
- **`seq`** — strictly increasing within a file, restarting at 1 in each.
  Entries can share a `t`, and writers on several threads interleave, so `seq`
  is the total order.
- **`kind`** — dotted namespace (`identify.*`, `gap.*`, `playhead.*`).

`t` is not wall clock. A Pi has no battery-backed clock: it boots with whatever
fake-hwclock restored, which is why `warn_if_clock_is_unset` exists. A journal
keyed on wall time would be unreadable from a process that ran before the clock
was set. Wall clock appears only in `started_at` on `process.started` and `at`
on transition and event entries. That is the timestamp the webhook sends, and a
different clock from the timing math (see CLAUDE.md). A field on the time base
(`clip_start_t`, `started_t`) is typed `Elapsed` in `entries.py`, which only
`journal.elapsed` produces, so a monotonic moment cannot be written into one.
`entries.time_base_keys()` lists them for a reader that shifts a journal onto
another origin (`example.export.rebase`).

### Reading one

Entries sort by `seq`. `journal.reader.read` yields each line as written, and
`journal.reader.lines` yields each parsed through `entries.parse` into the entry
type its `kind` declares, with its `seq` and `t` beside it. A reader that reads
fields matches on those types rather than on the kind's string and the line's
keys, so a renamed field is read in one place. `parse` builds the entry from the
type's declared fields alone: a key the type does not declare is ignored, a
field the line lacks takes the type's default, and a kind the reader predates
comes back as `entries.Unknown`, holding the line as read. Skip those rather
than treating them as an error: the schema grows, and an old reader should still
get what it understands out of a new journal. A field renamed since a journal
was written is read through the entry type's `upgrade`, which maps the old key
onto the new one, so the rename is applied where the line is parsed and nowhere
else. `process.started` contains `schema`, an integer bumped only on a breaking
change to an existing kind. Adding a kind or an optional field is not breaking.

The level trace is most of a journal, so a reader that only prints it (the
timeline `scripts/read_journal.py` renders) reads it as written and parses only
the entries it expands. `journal.reader.trace` lays `levels` entries out at one
resolution, each from where its blocks begin, filling a hole with the level
before it.

## Message style

An entry's `message()` is its terminal rendering. Each follows one shape so a
log is scannable:

```
Statement[; consequence] [(key=value, key=value)]
```

- Sentence case, no trailing period.
- Numbers, thresholds and flags go in the trailing `(k=v, …)` group, never
  inline in the prose. Keys are lowercase snake case.
- A release or identification renders as `Artist — "Title"`; a track renders as
  `A1 "Title"`.
- `;` joins a consequence to the statement it follows from.
- Units are explicit and consistent: `dBFS` for levels, `s` for seconds, `ms`
  for milliseconds.
- Present tense for what the program is about to do, past tense for what
  happened.

So `Identified Sault — A1 "Mama Bling" (confidence=95, offset_ms=11380)`, not
`Identified Sault — Mama Bling (A1)`.

## Files

The service runs for months, so a journal per process is a file that only grows:
at a second of level trace apiece it passes a gigabyte inside a year, and
`max_sessions` never gets to bound a directory holding one file. A journal per
record is the useful unit anyway, because debugging starts from the side that
misbehaved.

Files are named `<timestamp>-<artist>-<title>.jsonl`. The timestamp leads so
that lexical order stays chronological, and a file whose record is not yet known
is named by the timestamp alone until the first identification renames it.

The boundary is idle, but it cannot be drawn there. Playing side B after side A
crosses idle exactly like putting a different record on, and telling the two
apart takes an identification of what plays next. So a needle drop holds the
journal, and the identification settles where the held entries are written:

| what plays next                                                  | where its entries go            |
| ---------------------------------------------------------------- | ------------------------------- |
| the next side of the same record                                 | the open file (`next_side`)     |
| the same side again, at or past where the file's side had got to | the open file (`same_side`)     |
| the first record identified into the file                        | the open file (`first_record`)  |
| an onset that never became music                                 | the open file (`false_start`)   |
| a different record                                               | a new file (`different_record`) |
| a side out of order, side A after side B                         | a new file (`out_of_order`)     |
| the same side again, behind where the file's side had got to     | a new file (`restarted`)        |
| a side nothing could identify                                    | a new file (`unidentified`)     |

The reason appears on `journal.continued` or `journal.split`. Identification
says when it has given up, and that is what settles a hold as `unidentified`. A
hold still open when the process exits is written out by `journal.close` into
the file it was holding for, so a stop mid-hold loses nothing.

Each file is self-describing: it opens with its own `process.started`, holding
the config snapshot and, on every file but the first, `previous`, naming the one
before it. The file being left ends with `journal.split` naming the one taking
over, so the chain reads in either direction.

`max_sessions` bounds the directory, pruned at startup and at each new file.
Unnamed journals go first: a boot that fails before the needle goes down leaves
one, and a restart loop producing dozens of them would otherwise push every
named journal out within minutes. The open file is never pruned, whatever its
name: an unlinked file still takes the `journal.split` written to it, and the
new file's `previous` would name a file that is gone.

## Levels

Level entries are batched one per second, ten 100 ms blocks per entry:

```json
{"seq":88,"t":8.0,"kind":"levels","block_ms":100,"dbfs":[-52.3,...],"floor":-83.1}
```

The dBFS array is per block, so the trace is complete. The noise floor is
sampled once per entry, at its last block, because it moves slower than a block.
The state is not here: it is a conclusion drawn a layer above the measurement,
and joining the `turntable.transitioned` entries on `t` recovers it.

Settled quiet is the exception. A turntable spends its months quiet, and tracing
that per block costs ~12 MB a day to record that the room was silent. So once
the input has been continuously quiet for longer than any detection rule
measures quiet over, each journaled level becomes the loudest block of a
`[journal] idle_level_period_s` window: the loudest, not the mean, because the
trace exists to show what crossed a level bound, and averaging buries the needle
drop that failed to register. `block_ms` records the resolution the entry was
written at (1000 rather than 100 at the default), so a reader needs nothing else
to lay its levels back on the process's time base.

The rule is the duration of quiet, never the current level. Inter-track gaps and
run-outs are quiet too, and they are the stretches a journal is read for, so
coarsening on the level alone would throw away the evidence gap detection is
replayed against.

Levels recorded this way are also what lets a journal-only session become a test
example. See below.

## What to leave on, and what not to

**The files are worth leaving on**, so the starting config ships
`[journal] enabled = true`. They cost roughly 350 KB for a record played against
the ~400 MB of a WAV, and they are there for the session nobody planned to
debug. The switch is about the files alone: entries render to the terminal
either way, and `-v` decides which of them.

**The WAV stays opt-in**, on `--wav`. Audio is only needed to work on the layer
below the journal: changing how levels are measured (band edges, block size, a
new feature to separate groove noise from quiet music), or changing what gets
sent to the identifier (`clip_s`, `ring_s`, the retry clip). Everything
downstream of levels and identifier responses (turntable, playhead, album
session, sinks) the journal covers on its own.

When both exist, `wav.first_block` contains the `t` of the WAV writer's first
block. The writer starts before the analysis loop, so the WAV's sample 0 is not
`t=0`. Align with that entry rather than assuming a zero offset.

## Entry kinds

### Process

| kind                          | level   | payload                                                                          |
| ----------------------------- | ------- | -------------------------------------------------------------------------------- |
| `process.started`             | info    | `schema`, `version`, `started_at`, `config` (secrets omitted), `wav`, `previous` |
| `process.running`             | info    | `state`                                                                          |
| `process.stopped`             | info    | `reason`, `error`                                                                |
| `process.signal`              | info    | `signum`                                                                         |
| `journal.held`                | debug   | —                                                                                |
| `journal.continued`           | debug   | `reason`, `side`                                                                 |
| `journal.split`               | info    | `path`, `reason`                                                                 |
| `journal.named`               | debug   | `path`                                                                           |
| `clock.unset`                 | warning | `now`, `config_written_at`                                                       |
| `wav.started` / `wav.stopped` | info    | `path`                                                                           |
| `wav.first_block`             | debug   | `path`                                                                           |
| `wav.failed`                  | error   | `path`, `detail`                                                                 |
| `collection.loaded`           | info    | `releases`                                                                       |
| `source.exhausted`            | info    | —                                                                                |
| `audio.stalled`               | error   | `detail`                                                                         |
| `audio.dropped_blocks`        | warning | `total`, `since_last`                                                            |

### Offloaded work

Nothing that takes seconds runs in the analysis loop's own step, so these
entries show what happened to work that ran beside it. Grep for `loop.behind` on
a live Pi: the loop falling a block behind is the symptom that stopped the
pipeline detecting inter-track gaps, and a session with none of these entries is
the evidence that it stayed gone. It is rationed to one a minute, because a
loaded Pi is behind on every block and an entry per block would make the loop
later still.

| kind             | level   | payload            |
| ---------------- | ------- | ------------------ |
| `work.timed_out` | warning | `work`, `waited_s` |
| `work.failed`    | error   | `work`, `error`    |
| `work.stale`     | debug   | `work`, `reason`   |
| `loop.behind`    | warning | `behind_s`         |

### Levels and state

| kind                                                     | level | payload                                                 |
| -------------------------------------------------------- | ----- | ------------------------------------------------------- |
| `levels`                                                 | debug | `block_ms`, `dbfs[]`, `floor`                           |
| `turntable.transitioned`                                 | debug | `from_state`, `to_state`, `level_dbfs`, `floor`, `rule` |
| `gap.held`                                               | debug | —                                                       |
| `gap.continued`                                          | debug | —                                                       |
| `gap.arbitrating`                                        | debug | —                                                       |
| `gap.dropped`                                            | debug | `held`                                                  |
| `gap.flushed`                                            | debug | `with_resume`                                           |
| `run_out.held` / `run_out.dropped` / `run_out.confirmed` | debug | —                                                       |

### Identification

| kind                               | level   | payload                                                                                                                                                                                                        |
| ---------------------------------- | ------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identify.scheduled`               | debug   | `reason`, `delay_s`                                                                                                                                                                                            |
| `identify.deferred`                | debug   | `deferrals`, `delay_s`                                                                                                                                                                                         |
| `identify.request`                 | debug   | `attempt`, `seconds`, `clip_start_t`, `clip_end_t`, `bytes`, and the clip's measurement: `rate`, `samples`, `channel_imbalance_db`, `rms_dbfs`, `peak_dbfs`, `clamped`, `antialias_loss_db`, `above_cutoff_db` |
| `identify.response`                | debug   | `matched`, `latency_ms`, `raw`                                                                                                                                                                                 |
| `identify.unrecognized`            | info    | `attempt`                                                                                                                                                                                                      |
| `identify.below_min_confidence`    | info    | `artist`, `title`, `confidence`, `min_confidence`, `in_collection`, `title_form`                                                                                                                               |
| `identify.no_collection_match`     | info    | `artist`, `title`, `confidence`                                                                                                                                                                                |
| `identify.rejected_credit`         | debug   | `confidence`, `identified`, `credited`, `agreement`, `required`                                                                                                                                                |
| `identify.credit_waived`           | info    | `confidence`, `identified`, `credited`, `title`                                                                                                                                                                |
| `identify.rejected_unreachable`    | info    | `confidence`, `matched`, `playhead`                                                                                                                                                                            |
| `identify.accepted_low_confidence` | info    | `confidence`, `position`                                                                                                                                                                                       |
| `identify.accepted`                | info    | `release_id`, `artist`, `position`, `title`, `confidence`, `play_offset_ms`, `sample_end_ms`, `medley_part`                                                                                                    |
| `identify.gave_up`                 | warning | `attempts`                                                                                                                                                                                                     |
| `identify.refused`                 | warning | `code`, `detail`, `cool_off_s`                                                                                                                                                                                 |

`identify.request` records the clip's start and end as `t`, so the exact audio
the identifier was given can be cut out of the WAV. `identify.response` keeps
the raw body: it is small, and it contains fields the parser ignores today.

`identify.request` also measures the clip itself, because a fingerprint that
missed says nothing about why, and a record the identifier has never indexed has
to be told apart from a clip this program damaged. Each number answers for one
step of the clip's assembly. `samples` at `rate` is how much audio the ring
held, short of `seconds` when the request came early. `channel_imbalance_db` is
how far apart the channels were before the downmix averaged them, so a cartridge
channel out or an unplugged lead reads as a fault rather than as music 6 dB
down. `clamped` counts the samples that would not fit int16, which the
anti-alias filter's ringing produces on a record mastered near full scale, and
which used to wrap to the opposite polarity. `antialias_loss_db` is what the
filter removed and `above_cutoff_db` what sat above its cutoff, both absent
where no filter ran: a loss near zero beside a high `above_cutoff_db` is a
filter that ran and did nothing, and one number cannot say that on its own.

`rms_dbfs` and `peak_dbfs` are of the clip as sent, which is the only level the
identifier works from. Their band is neither the trace's nor the whole spectrum:
the filter has taken everything above 3360 Hz, and everything below the trace's
300 Hz is still there, so a warped record reads loud here while its music is
quiet. Don't subtract one from the other. The downmix's own level is this plus
`antialias_loss_db`.

`identify.rejected_credit` records the bar it held the credit to in `required`.
`identify.credit_waived` is the one case that bar is set aside: the title, as
given and whole, names the credited artist's work and nobody else's, as learned
from MusicBrainz (`work.learned`), so a credit that disagrees is a cover of it.
A weak match on a record the playhead is already following is held to the track
beside the needle as well, so a credit agreeing at 0.6 corroborates it. A weak
match with no playhead behind it rests on the credit alone and is held to 0.8.
Not to the 1.0 that whole-word containment scores, because a genuine credit
written in another word order reaches 0.49, and dropping a correct answer costs
the attempt and can leave the side unidentified.

`identify.accepted` records `sample_end_ms` beside the play offset because the
two together are the anchor: the identifier matches a region of the clip and
measures the offset against the end of that region, so the track started at
`clip_start_t + sample_end_ms - play_offset_ms`. Reading the offset against the
clip's end instead puts the start seconds late, and by an amount that varies per
call, so an audit that assumes one reading cannot tell a misplaced anchor from a
misplaced needle.

### Playhead and durations

| kind                                                    | level          | payload                                                                                                                |
| ------------------------------------------------------- | -------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `playhead.seeded`                                       | debug          | `release_id`, `position`, `title`, `started_t`, `duration_ms`, `duration_source`, `before_music_ms`, `before_quiet_ms` |
| `playhead.resume`                                       | debug          | `gap`, `advanced`, `ask`, `offset_ms`, `duration_ms`                                                                   |
| `playhead.overrun`                                      | info           | `position`, `title`, `offset_ms`, `duration_ms`, `overrun_s`                                                           |
| `playhead.unsettled`                                    | debug          | `readings`, `boundaries`                                                                                               |
| `playhead.settled`                                      | debug          | —                                                                                                                      |
| `playhead.reset`                                        | debug          | —                                                                                                                      |
| `duration.discarded`                                    | debug          | `position`, `reason`, `observed_ms`                                                                                    |
| `duration.observed`                                     | debug          | `release_id`, `position`, `observed_ms`                                                                                |
| `duration.cache_unwritable` / `duration.cache_writable` | warning / info | `path`, `error`                                                                                                        |

`duration_source` is `tracklist`, `fingerprint` (seeded from the identification)
or `none`. Which one was in force decides whether the verify bands, near-end gap
rule and overrun check were armed, and whether the playhead may advance locally
on them. Cached observed durations reach the tracklist before the playhead reads
it and are trusted the same way, so they read as `tracklist`.

`before_music_ms` is how far inside the preceding quiet a seed's anchor fell,
absent where it fell on music. `before_quiet_ms` is how far before that quiet
began it fell, while the track before was still playing. Such an offset was
measured on an edit with a longer intro than the pressing's, so the anchor
stands, and where a track was tracked before it the span it would close is
discarded as `anchor_before_quiet`. The quiet is the first since the tracked
track's span began that no resume settled as a rest inside it. The anchor is not
moved for the error: the quiet's own end is a level crossing plus a debounce,
and a soft attack reaches that later than it begins, so correcting to it costs
more than the error it removes. On one reviewed side the attack is at 1973.3 s,
the first block over the music threshold at 1973.7, and the confirmed transition
at 1976.9. A few hundred milliseconds on one track is the threshold lag; seconds
on every track of a record is the identifier measuring its offsets against a
different edit.

### Collection

| kind                             | level   | payload                                                                                                   |
| -------------------------------- | ------- | --------------------------------------------------------------------------------------------------------- |
| `collection.release`             | debug   | `discogs_id`, `artist`, `title`, `tracklist[]`, `cover_image`, `genres`, `styles`, `date_added`, `rating` |
| `collection.fetched`             | info    | `releases`                                                                                                |
| `collection.fetch_requested`     | info    | `signum`                                                                                                  |
| `collection.fetch_failed`        | warning | `error`                                                                                                   |
| `collection.release_unavailable` | info    | `release_id`, `status`                                                                                    |
| `collection.additions`           | info    | `added`, `releases[]`                                                                                     |
| `collection.no_additions`        | info    | —                                                                                                         |
| `collection.additions_failed`    | warning | `error`                                                                                                   |
| `collection.awaiting_new`        | info    | `artist`, `title`                                                                                         |
| `collection.cache_unwritable`    | warning | `path`, `error`                                                                                           |
| `collection.cache_stale`         | warning | `releases`, `error`                                                                                       |

### Works

| kind                                            | level          | payload                                              |
| ----------------------------------------------- | -------------- | ---------------------------------------------------- |
| `work.learned`                                  | debug          | `credit`, `title`, `found`, `unambiguous`, `names[]` |
| `duration.learned`                              | debug          | `release_id`, `tracks`, `formats[]`                  |
| `duration.unlearned`                            | debug          | `release_id`, `reason`                               |
| `duration.learn_failed`                         | warning        | `release_id`, `error`                                |
| `work.pass`                                     | info           | `tracks`                                             |
| `work.pass_failed`                              | warning        | `error`                                              |
| `work.learn_failed`                             | warning        | `credit`, `title`, `error`                           |
| `work.cache_unwritable` / `work.cache_writable` | warning / info | `path`, `error`                                      |

`work.learned` is written once per credit and title as the pass learns what
MusicBrainz files under it: `names` is the other names of the works credited to
the artist, in any language, and `unambiguous` whether every work filed under
the title is theirs. `found` is false where nothing is filed under it.
`duration.learned` is written once per release listing no duration for some
track, when a pressing filed elsewhere with the same tracklist lends its
lengths, never for a side's last track; `duration.unlearned` records why none
did (`no_release`, `tracklist_differs`). A learned duration reads as `learned`
in `duration_source`, is trusted as a seeded one is, and ranks below both a
published and an observed duration; the tracklist marks it `duration_learned`.
What a pass learns reaches the tracklists when the pass ends.
`work.learn_failed` and `duration.learn_failed` are a title or release skipped
this pass; `work.pass_failed` is the source stopping the pass, which runs again
after the interval a failed fetch waits.

`collection.release` is written once per release per session, the first time one
is matched. Which tracklist was in force decides the timing model, and a Discogs
edit or an observed-duration overlay changes it under sessions that otherwise
look alike. A track lists `work` where something was learned about it (see
`work.learned`), because that decides whether a cover is accepted, and a learned
duration is in `duration_ms` like an observed one. It is also everything a
replay needs to run the session again without reaching Discogs.

### Output

| kind                                       | level   | payload                                                                                       |
| ------------------------------------------ | ------- | --------------------------------------------------------------------------------------------- |
| `event.dispatched`                         | info    | `event`, `at`                                                                                 |
| `event.track_identified`                   | info    | `at`, `track_position`, `track_title`, `corrects`                                             |
| `event.track_ended`                        | info    | `at`, `side_ended`                                                                            |
| `event.playback_ended`                     | info    | `at`, `record_ended`, `suggestion_release_id`, `fact_shape`                                   |
| `sink.failed`                              | error   | `sink`, `phase`, `error`                                                                      |
| `webhook.posted`                           | debug   | `event`, `attempt`                                                                            |
| `webhook.dropped`                          | warning | `event`, `attempts`                                                                           |
| `eink.unavailable`                         | warning | `driver`                                                                                      |
| `eink.painted`                             | debug   | `screen`, `refresh`, `woke`, `cause`                                                          |
| `eink.standing`                            | debug   | `screen`, `hold_s`                                                                            |
| `eink.slept`                               | debug   | —                                                                                             |
| `eink.render_failed` / `eink.panel_failed` | error   | `error`, `action` (panel only)                                                                |
| `eink.unshaped_text`                       | warning | —                                                                                             |
| `eink.cs_unparkable`                       | debug   | —                                                                                             |
| `eink.close_skipped`                       | warning | `waited_s`                                                                                    |
| `service.notify_failed`                    | debug   | `error`                                                                                       |
| `history.listen_recorded`                  | debug   | `path`, `seconds`, `artist`, `title`, `position`                                              |
| `history.listen_corrected`                 | info    | `path`, `found`, `artist`, `title`, `position`                                                |
| `recommend.suggested`                      | info    | `release_id`, `artist`, `title`, `affinity`, `shared`, `last_played`, `observed`, `held_back` |
| `recommend.nothing`                        | debug   | —                                                                                             |
| `facts.told`                               | info    | `text`, `shape`, `group`, `passed_over`                                                       |
| `facts.nothing`                            | debug   | `reason`, `shapes`                                                                            |
| `facts.place_unresolved`                   | debug   | `company`                                                                                     |

The `event.*` entries are what the sinks received; `turntable.transitioned` is
what the turntable produced. They differ whenever a gap or run-out is held, so
both are recorded. An event that contains nothing but its name and its moment (a
playback started, a track started) is an `event.dispatched`. An event that
contains more has a kind of its own, with the fields that exist for it, so a
reader never finds a field that means nothing on the event it is on. A journal
written before the split holds every event as an `event.dispatched` carrying
every field. It still parses, as that kind, and the fields the kind no longer
declares are dropped on the way in, like any key a type does not declare.

`process.stopped`'s `reason` is `stopped` for a stop asked for, `interrupted`
for an exit the process did not choose (a `KeyboardInterrupt` with no handler
installed, or the loop being cancelled), `crashed` for an exception, with the
exception's `repr` in `error`, and `audio_stalled` for a capture device that
went quiet. A stop asked for while the collection was still loading is a
`stopped` like any other, because the handlers are installed before that fetch.

`facts.told`'s `passed_over` is every other shape that fired, with its group, in
the order the ranking put them. The ranking prefers the group used least
recently and then the rarest shape, so a count of what fired says nothing about
whether a rotation worked: two facts from one group in a row is a failure only
if another group had something to say.

`corrects` marks the one break in the ordinary sequence of events: an
identification that replaced an earlier conclusion rather than naming the track
a `track_started` had already been reported for. A segue the overrun check
caught reaches the sinks as one of these and as no boundary of its own, so a
journal without the flag shows a bare identification where a track changed.

`eink.slept` and `eink.painted`'s `woke` say what the panel was doing between
frames. A panel sleeps after a screen has stood untouched, and the manual asks
for a clear on the first refresh after that, so a full refresh onto a woken
panel blanks the screen to white before it draws. Someone watching sees a blank
where an ordinary frame flashes, and without these two the journal shows the
same run of `eink.painted` either way. `cause` says what asked for a draw: the
event the sinks received, or one of the sink's own timers. `eink.standing`
follows a screen asking to be read (the end of a side, the suggestion) and
records the hold after which the sink must blank, since no event follows an
ending and a screen that never blanked is otherwise an absence.

`refresh` is what the panel drove, not what the sink asked for. A panel that
cannot refresh in part right now, one woken from sleep or turned a quarter turn,
draws the frame in full instead. Recording the request would leave a flash
nobody reading the journal could account for.

## Secrets

The `config` snapshot on `process.started` omits the `secrets` section.
`identify.request` records the clip's size and window but never the access key,
the timestamp or the HMAC signature. `tests/journal/test_journal.py` asserts a
journal written from a config that includes credentials contains none of them.

## Examples are journals

`examples/<name>/data.jsonl` is a journal: same reserved keys, same entry
classes, same reader, written through the same `line()`. Most of its entries
come straight out of a session's own journal: `process.started`,
`collection.release`, `levels`. `scripts/export_example.py` reads a journal and
writes one, and `now_spinning/example/export.py` holds the derivation, so what
every committed example asserts is tested. Since a journal already holds one
record played, the file to export is the one named for that record. The export
shifts `t` so the level trace starts at zero, because a file opened hours into a
process does not start there, and lays coarse idle levels back out at the
trace's own resolution through `journal.reader.trace`. `example.load` lays an
example out through the same function. The one difference between the two is
where a `levels` entry's blocks begin: a session writes an entry after its last
block, so its span ends at the entry's `t`, and an example writes one before its
first, so its span starts there.

A journal cannot supply ground truth: it records what the pipeline believed, and
an example records what was playing. A track the pipeline missed leaves nothing
in the journal to recover it from. That is the `truth.*` namespace in
`example/__init__.py`, whose entries subclass `Entry` like any other, so the
format never diverges even though the meaning does. It is in the example package
rather than the journal package because it is the example format and holds a
`Release`, and the journal package imports nothing of ours:

| kind                   | payload                                                                                                    |
| ---------------------- | ---------------------------------------------------------------------------------------------------------- |
| `truth.track_start`    | `position`, `anchor` (`fingerprint` \| `mismatch` \| `boundary` \| `extrapolated` \| `manual` \| `legacy`) |
| `truth.identification` | `position`, `title`, `album`, `duration_ms`, `confidence`, `matched`                                       |
| `truth.noise_floor`    | `dbfs`                                                                                                     |

Track starts are measured, and the anchor (`example.Anchor`) records how. A
fingerprint's `play_offset_ms` is where the needle had got to in the recording
by `sample_end_time_offset_ms` into the clip, so the track began that far before
`clip_start_t`. Retries of the same track then agree to a tenth of a second.
Where nothing was named, the level trace does the timing instead: music rising
out of the gap before a track falls within a tenth of a second of a fingerprint
measuring the same start. Only a track with neither falls back to running
durations out, and it is marked as the guess it is.

A `truth.identification` is one answer the identifier gave, in the order it gave
it: its confidence, the album it named, a title the tracklist doesn't have, or
`matched: false`. A replay is answered as the session was answered. See
examples/readme.md for the workflow.

`truth.noise_floor` is what the floor had reached when the file opened, taken
from the first transition's own `floor`. A journal opens on a needle drop, so
its trace holds none of the idle the floor was learned over, and a replay left
to learn one from the trace holds the unlearned default through the first side
and reads that side's groove-quiet gaps as the needle being lifted.

## Errors

Entries for a failure contain `error` (the exception's `repr`, which is what the
message shows) and `traceback` (the formatted stack, journal-only). The terminal
stays one line per entry, and the stack is kept in the journal rather than
scrolling past.

## Implementation

`now_spinning/journal/entries.py` defines one frozen dataclass per kind, each
declaring its `kind`, its log `level`, and a `message()`. All of them, in one
file, on purpose: the whole schema is then surveyable at once, and the
house-style tests can find every entry by walking the module. The cost is that
adding a feature usually edits this package too, which is accepted — what is not
accepted is the package knowing anything about the features. It imports nothing
of ours but itself, and a boundary that would need a `Release` takes scalars
instead. `now_spinning/journal/writer.py` holds the `JournalFile`, which
serializes the entry to the file and hands `message()` to the logger, so the two
can never disagree.

Writes go under a lock rather than through a queue: they are small and buffered,
several threads produce them (sink workers, the collection's fetch worker), and
a lock keeps `seq` in emission order where a queue would not.

`now_spinning/journal/segments.py` decides which file each entry belongs in, and
drives the `hold`/`commit`/`rotate`/`rename` of a `JournalFile` it is handed to
put it there. It owns the names and the pruning too, so a `JournalFile` is only
ever told which file to write. Holding is what the split rule costs. The
alternative is journaling to a file a later record may prove to be the wrong
one, and that cannot be taken back.

`now_spinning/journal/__init__.py` composes the two and is the whole of what a
caller sees. Entries go through `journal.write`, and the three moments the
boundaries are drawn from arrive the same way: `journal.playback_began` at a
needle leaving idle, `journal.identified` at an identification arriving (as a
`NamedEntry` — the release id, artist, title and side a journal needs, not a
`Release`, so the package everything imports depends on no feature package),
`journal.unidentified` when identification gives up, and
`journal.playback_ended` at playback settling back to idle. So the analysis
layers announce what happened and hold no journal of their own, and how the
files open, hold and rotate stays inside the two modules below. `configure` and
`start` hand nothing back, so `hold`, `commit` and `rotate` are not one call
away from a caller. What a caller may ask is `journal.path()`.
`journal.write_once` is the same write bounded to one per file, for an entry
whose file is what makes it worth repeating (the tracklist in force). An entry
parked by a hold keeps its key in whichever file it is written to, so that file
never takes it twice.

The journal is a module-level singleton, installed once in `__main__`, mirroring
how `logging` is used everywhere in this codebase: `journal.start` for a process
that writes files, `journal.configure` for one that renders to the terminal
alone, which is what tests and `durations-report` get. The clock is injected
there, and `journal.set_clock` moves whatever journal is installed onto another
one. A replay drives the analysis on a clock of its own and stamps every
`Elapsed` field from it, so `example.replay.drive` installs that clock, and `t`,
`clip_start_t` and `started_t` are all on the replay's time.

**The journal is never filtered by log level**, which is what it exists for.
`-v` controls the terminal only, while a production process still journals every
debug-level decision.
