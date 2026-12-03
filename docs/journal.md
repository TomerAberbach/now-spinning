# The journal

Every process writes a journal: one line per thing that happened, timed from
when the process began, one file per record played. The journal is the account
of an album session, and every line the terminal shows is one entry's message.
When an album session misbehaved, the journal is what to read, with the tools in
[debugging.md](debugging.md). What each kind records is explained in the
document of what writes it: [the audio signal](audio-signal.md),
[the turntable](turntable.md), [identification](identification.md),
[the playhead](playhead.md), [durations](durations.md),
[the collection](collection.md), [the webhook](webhook.md),
[the panel](eink.md), [facts](facts.md) and [suggestions](suggestions.md).

## Format

A journal is [JSONL](https://en.wikipedia.org/wiki/JSON_streaming): one JSON
object per line, appended in order, never rewritten. Each line is an **entry**
with three reserved keys. Everything else on the line is that entry's own
fields, and a field left empty is left off the line rather than written as
`null`.

```json
{"seq":412,"t":37.4,"kind":"identify.accepted","release_id":1234567,"position":"A1","title":"Mama Bling","artist":"Sault","confidence":95,"play_offset_ms":11380,"clip_end_ms":10460}
```

- `seq` counts up from 1 within each file. Entries can share a `t`, and more
  than one part of the process writes at once, so `seq` is the order things
  happened in.
- `t` is seconds since the process began on the **time base**, the monotonic
  clock every layer is given, or a replay's virtual clock. An entry's `t` is
  where in a [WAV](https://en.wikipedia.org/wiki/WAV) to listen, offset by where
  the WAV began (`wav.first_block`). One origin spans every file a process
  writes, so a second file's entries start wherever the first left off.
- `kind` names what happened, in a dotted namespace (`identify.accepted`,
  `playhead.seeded`).

`t` is on the time base rather than the wall clock, because a Raspberry Pi boots
with whatever time it last saved, and a journal keyed on wall time would be
unreadable from a process that ran before the clock synced. The wall clock
appears in `started_at` on `process.started`, and in `at` on the entries that
record an event reaching the **sinks**, the webhook, panel and history that
react to playback. That `at` is the timestamp the webhook sends.

`process.started` contains `schema`, a number that moves only when an existing
kind changes meaning. Adding a kind or an optional field leaves it unchanged,
and a reader keeps a line of an unrecognised kind rather than failing.

## Files

A journal is one file per record played, because debugging starts from the
record that misbehaved. Files are named `<timestamp>-<artist>-<title>.jsonl`,
with the timestamp first so that alphabetical order is chronological. A file
whose record is unknown is named by the timestamp alone, and the first
identification into it renames it.

### Where a file divides

The sides of one play are in one file, and history counts a play the same way:
sides of one record within an hour of each other. The boundary between records
is idle. Idle cannot draw the boundary by itself, though: playing side B after
side A crosses idle exactly like putting a different record on. Telling the two
apart takes an identification of what plays next, so the journal **holds** its
entries at a needle drop, and what plays next **settles** where the held entries
go:

| What plays next                                                    | Where its entries go | Reason on the entry |
| ------------------------------------------------------------------ | -------------------- | ------------------- |
| The first record identified into this file                         | The open file        | `first_record`      |
| The next side of the same record                                   | The open file        | `next_side`         |
| The same side again, at or past the track the file had reached     | The open file        | `same_side`         |
| A needle drop lifted before anything was asked about it            | The open file        | `false_start`       |
| A different record                                                 | A new file           | `different_record`  |
| A side out of order, side A after side B                           | A new file           | `out_of_order`      |
| The same side again, behind the track the file had reached         | A new file           | `restarted`         |
| The next side or the same side again, after more than an hour idle | A new file           | `another_play`      |
| A side nothing could identify                                      | A new file           | `unidentified`      |
| Any other side, where no file could be opened or written           | A new file           | `reopened`          |

The reason is recorded on `journal.continued` or `journal.split`. The hold
begins before the needle drop is written, so a file opens on its own drop. A
side counts as unidentified when its playback ends with the identifier asked and
nothing identified, or when one more answer fails after the identifier was given
up on, other than a late attempt. With nothing tracked, the next gap asks the
identifier to arbitrate, and an answer there still names the record and settles
the hold with the right reason. Where the open file holds a record and the side
went on within an hour of it, only the playback ending counts the side
unidentified, because a later track can still name it as the next side. A file
opened for an unidentified side takes its name from a later identification in
the same playback. An identification in a later playback splits again, as
`different_record`. A hold still open when the process exits is written into the
file it was holding for.

Held entries stay off the disk until the hold settles, which can take a whole
side. `now-spinning snapshot` prints the open file as settling now would leave
it, held entries included, and leaves them held.

Each file stands alone. It opens with its own `process.started`, holding the
config in force and, on every file but a process's first, `previous`, the name
of the file before it. The file being left ends with `journal.split` recording
the file taking over, so the chain reads in either direction.

A file that cannot be opened or written ends there, and listening goes on with
no file open until the next one divides off. Entries still reach the terminal.
The failure is logged once until a file opens again, and is the only message
that is no entry's.

## Levels

The level trace is most of a journal: every block's level, as the audio signal
defines it, with the noise floor beside it. While a record plays, levels are
batched one entry per second:

```json
{"seq":88,"t":8.0,"kind":"levels","block_ms":100,"dbfs":[-52.3,...],"floor":-83.1}
```

`dbfs` holds one level per block, so the trace is complete, and `floor` is the
noise floor as it stood at the entry's last block. The entry omits the
turntable's state, a conclusion drawn above the measurement: joining
`turntable.transitioned` entries on `t` recovers it.

Long silence is traced more coarsely, because a turntable spends its days
silent. Once the silence has outlasted every turntable rule still judging it,
each journaled level covers `idle_level_period_s` of audio instead of one block
and holds the loudest block in that period, so a needle drop that failed to
register still shows. `block_ms` records the period each level covers. The
trigger is the length of the silence, never the current level, because gaps
between tracks and run-outs are silence too, and they are the stretches a
journal is read for.

## The terminal and `-v`

Every entry has a log level: debug, info, warning or error. The terminal shows
entries at info and above, and `-v` adds the debug entries. The files always
hold every entry, whatever the terminal shows, because an album session nobody
planned to debug still needs its debug entries.

`[journal] enabled` is about the files alone. With it off, the process prints
each entry's message to the terminal exactly as before and writes no file.

## Message style

Each entry's message is one terminal line, in one shape:

```
Statement[; consequence] [(key=value, key=value)]
```

- Sentence case, and no trailing period.
- Numbers, thresholds and flags go in the trailing `(key=value, …)` group, never
  inline in the prose. Keys are lowercase snake case.
- A message writes a release as `Artist — "Title"`, and a track as `A1 "Title"`.
- A semicolon joins a consequence to the statement it follows from.
- Units are explicit and consistent: `dBFS` for levels, `s` for seconds, `ms`
  for milliseconds.
- Present tense for what the process is about to do, and past tense for what
  happened.

So `Identified Sault — A1 "Mama Bling" (confidence=95.0, play_offset_ms=11380)`
rather than `Identified Sault — Mama Bling (A1)`.

## Entry kinds

A field in brackets is a list. Every kind that records a failure contains
`error`, the exception as text, which the terminal shows, and `traceback`, the
formatted stack, which stays in the file so the terminal remains one line per
entry.

### Process

| Kind                    | Level   | Fields                                                  |
| ----------------------- | ------- | ------------------------------------------------------- |
| `process.started`       | info    | `schema`, `version`, `started_at`, `config`, `previous` |
| `process.running`       | info    | `state`                                                 |
| `process.stopped`       | info    | `reason`, `error`                                       |
| `process.signal`        | info    | `signum`                                                |
| `clock.unset`           | warning | `now`, `config_written_at`                              |
| `source.exhausted`      | info    |                                                         |
| `audio.stalled`         | error   | `detail`                                                |
| `audio.dropped_blocks`  | warning | `total`, `since_last`                                   |
| `loop.behind`           | warning | `behind_s`                                              |
| `service.notify_failed` | debug   | `error`, `traceback`                                    |

`process.stopped`'s `reason` records how the process exited:

| `reason`        | The exit                                       |
| --------------- | ---------------------------------------------- |
| `stopped`       | A stop that was asked for                      |
| `interrupted`   | An exit that was not asked for                 |
| `crashed`       | An exception, with the exception in `error`    |
| `audio_stalled` | An audio device that stopped delivering blocks |

`clock.unset` records a process that started on a clock older than its own
config. `loop.behind` records the analysis loop falling more than a block behind
the audio. The blocks it skips are never measured, so a short gap between tracks
can go unseen.

### Journal files

| Kind                | Level | Fields           |
| ------------------- | ----- | ---------------- |
| `journal.held`      | debug |                  |
| `journal.continued` | debug | `reason`, `side` |
| `journal.split`     | info  | `path`, `reason` |
| `journal.named`     | debug | `path`           |

### Recording the audio

| Kind                  | Level   | Fields                  |
| --------------------- | ------- | ----------------------- |
| `control.listening`   | debug   | `path`                  |
| `control.unavailable` | warning | `path`, `detail`        |
| `control.malformed`   | warning |                         |
| `web.listening`       | info    | `port`                  |
| `recording.requested` | info    | `record_s`              |
| `recording.refused`   | warning | `reason`, `detail`      |
| `wav.started`         | info    | `path`                  |
| `wav.first_block`     | debug   | `path`                  |
| `wav.continued`       | debug   | `path`, `first_block_t` |
| `wav.padded`          | warning | `path`, `padded_s`      |
| `wav.stopped`         | info    | `path`                  |
| `wav.failed`          | error   | `path`, `detail`        |

`control.listening` records the socket a running process takes requests on, and
`control.unavailable` a process that takes none, because another process is
listening on the socket or it could not be opened. `control.malformed` records a
request the process has no meaning for, which a client of another version can
send. `recording.refused`'s `reason` is `recording` (one is already running),
`duration` (out of bounds), `journal_off` (no journal file is open),
`unwritable` or `stopping`. A recording is renamed with its journal, so each
`wav.*` entry contains the name at the time it was written. A connection that
fails in a way the client did not cause is journaled as `offload.failed` with
`task` set to `control`.

`wav.first_block` records the `t` of the first block written to the WAV. A
recording starts partway through the process, so the WAV's first sample is not
`t=0`. A split moves a recording still running into the new file, and
`wav.continued` opens its part of that file with `first_block_t`, the `t` of the
`wav.first_block` the file before holds. `wav.padded` records audio the recorder
dropped because the disk fell behind. The WAV holds zeros in its place, so later
samples stay aligned with the journal's `t`.

### Offloaded work

Work that takes seconds runs outside the analysis loop's own step.

| Kind                | Level   | Fields                       |
| ------------------- | ------- | ---------------------------- |
| `offload.timed_out` | warning | `task`, `waited_s`           |
| `offload.failed`    | error   | `task`, `error`, `traceback` |
| `offload.stale`     | debug   | `task`, `reason`             |

`offload.stale` is a result that arrived after what was playing had changed, and
was dropped for it.

### Levels and the turntable

| Kind                      | Level | Fields                                                  |
| ------------------------- | ----- | ------------------------------------------------------- |
| `levels`                  | debug | `block_ms`, `dbfs[]`, `floor`                           |
| `turntable.transitioned`  | debug | `from_state`, `to_state`, `level_dbfs`, `floor`, `rule` |
| `turntable.window_closed` | debug | `off_the_floor`, `level_dbfs`                           |
| `floor.adoption`          | debug | `adoption`                                              |
| `gap.held`                | debug |                                                         |
| `gap.continued`           | debug |                                                         |
| `gap.arbitrating`         | debug |                                                         |
| `gap.dropped`             | debug | `held`                                                  |
| `gap.settled`             | debug | `with_resume`                                           |
| `run_out.held`            | debug |                                                         |
| `run_out.dropped`         | debug |                                                         |
| `run_out.settled`         | debug |                                                         |

`turntable.transitioned` contains the two states and the rule that concluded the
transition. `turntable.window_closed` records each whole window of silence the
silence and run-out rules judge, whether or not one concluded on it.
`floor.adoption` records each change in what the noise floor may adopt:
`quieter` is the stretch in `idle` or `stopped` after any block louder than
quiet, the side's music included, when the floor only falls. The `gap.*` and
`run_out.*` entries record a silence held back until what followed it settled
whether it was a gap between tracks, the end of a side, or the needle being
lifted.

### Identification

| Kind                            | Level   | Fields                                                                                                                                                                                                |
| ------------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `identify.scheduled`            | debug   | `reason`, `delay_s`                                                                                                                                                                                   |
| `identify.request`              | debug   | `attempt`, `seconds`, `clip_start_t`, `clip_end_t`, `bytes`, `rate`, `samples`, `channel_imbalance_db`, `rms_dbfs`, `peak_dbfs`, `clamped`, `antialias_loss_db`, `above_cutoff_db`, `late`, `stretch` |
| `identify.returned`             | debug   | `recognized`, `latency_ms`, `raw`                                                                                                                                                                     |
| `identify.unrecognized`         | info    | `attempt`                                                                                                                                                                                             |
| `identify.refused`              | warning | `code`, `detail`, `cool_off_s`                                                                                                                                                                        |
| `identify.clip_saved`           | debug   | `attempt`, `path`                                                                                                                                                                                     |
| `identify.below_min_confidence` | info    | `artist`, `title`, `confidence`, `min_confidence`, `in_collection`, `title_form`                                                                                                                      |
| `identify.not_in_collection`    | info    | `artist`, `title`, `confidence`                                                                                                                                                                       |
| `identify.rejected_credit`      | debug   | `confidence`, `identified`, `credited`, `agreement`, `required`                                                                                                                                       |
| `identify.credit_waived`        | info    | `confidence`, `identified`, `credited`, `title`                                                                                                                                                       |
| `identify.rejected_unreachable` | info    | `confidence`, `reading`, `playhead`                                                                                                                                                                   |
| `identify.accepted`             | info    | `release_id`, `artist`, `position`, `title`, `confidence`, `play_offset_ms`, `clip_end_ms`, `medley_part`, `low_confidence`                                                                           |
| `identify.gave_up`              | warning | `attempts`                                                                                                                                                                                            |

Every identify call ends in exactly one outcome entry. `identify.unrecognized`
and `identify.refused` are outcomes in themselves. An answer that contained an
identification is followed by one of `identify.accepted`,
`identify.below_min_confidence`, `identify.not_in_collection`,
`identify.rejected_credit` or `identify.rejected_unreachable`, and that entry
records why the answer stood or fell. `identify.accepted` sets `low_confidence`
where the answer was below the full confidence bar and owning the record
admitted it. `identify.gave_up` follows a track's last attempt, and the late
attempts follow it.

`identify.request` records the clip's start and end on the time base, so the
exact audio the identifier was given can be cut out of a WAV. It also measures
the clip, so a record the identifier has never indexed can be told apart from a
clip this program damaged:

| Field                   | Records                                                                                                                             |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `samples` at `rate`     | How much audio was held, short of `seconds` when the request came early                                                             |
| `channel_imbalance_db`  | How far apart the channels were before they were mixed down, so a cartridge channel out reads as a fault rather than as quiet music |
| `clamped`               | How many samples overflowed the sample format                                                                                       |
| `antialias_loss_db`     | What the [anti-alias filter](https://en.wikipedia.org/wiki/Anti-aliasing_filter) removed, absent where no filter ran                |
| `above_cutoff_db`       | What was above the filter's cutoff, absent where no filter ran                                                                      |
| `rms_dbfs`, `peak_dbfs` | The clip as sent, in a band that differs from the level trace's, so they cannot be compared with the trace                          |
| `stretch`               | How many times longer the clip as sent played than the audio it was made from, absent where it was sent as played                   |

`identify.returned` keeps the raw body, which holds every identification the
identifier ranked, including ones the parser ignores today.

`identify.accepted` records `clip_end_ms` beside `play_offset_ms` because
together they are the anchor, the moment that pins the track's start to the time
base: `play_offset_ms` is where the region the identifier matched ends in the
track, and `clip_end_ms` where it ends in the clip, so the track started at
`clip_start_t + clip_end_ms - play_offset_ms`. Both are in the audio as played:
where the request has a `stretch`, they are the identifier's own offsets divided
by it. `medley_part` is set where the identification and the track share only
part of a medley.

### Playhead and durations

| Kind                 | Level | Fields                                                                                                                   |
| -------------------- | ----- | ------------------------------------------------------------------------------------------------------------------------ |
| `playhead.seeded`    | debug | `release_id`, `position`, `title`, `started_t`, `duration_ms`, `duration_source`, `before_music_ms`, `before_silence_ms` |
| `playhead.resume`    | debug | `gap`, `advanced`, `ask`, `offset_ms`, `duration_ms`, `release_id`, `position`                                           |
| `playhead.overrun`   | info  | `position`, `title`, `offset_ms`, `duration_ms`, `overrun_s`                                                             |
| `playhead.unsettled` | debug | `readings`, `boundaries`                                                                                                 |
| `playhead.settled`   | debug |                                                                                                                          |
| `playhead.reset`     | debug |                                                                                                                          |
| `duration.observed`  | debug | `release_id`, `position`, `observed_ms`, `started_t`, `ended_t`                                                          |
| `duration.discarded` | debug | `position`, `reason`, `observed_ms`                                                                                      |

`duration_source` is `tracklist`, `fingerprint`, `learned` or `none`, and
records where the duration the playhead is timing against came from: a published
or observed duration, a seeded one, a learned one, or none. `before_music_ms` is
how far inside the preceding silence a seed's anchor fell, absent where it fell
on music, and `before_silence_ms` how far before that silence began, while the
track before was still playing. `duration.discarded`'s `reason` is one of
`unanchored`, `anchor_before_silence`, `no_boundary`, `not_the_next_track`,
`implausible` and `last_of_side`. `duration.observed`'s `started_t` and
`ended_t` are where the span began and closed: the track's anchor and the next
track's, each moved to the music where it fell in a lead-in. `playhead.resume`'s
`release_id` and `position` are the track the playhead holds after the resume,
which an advance moved.

### Collection

| Kind                             | Level   | Fields                                                                                                    |
| -------------------------------- | ------- | --------------------------------------------------------------------------------------------------------- |
| `collection.loaded`              | info    | `releases`                                                                                                |
| `collection.release`             | debug   | `discogs_id`, `artist`, `title`, `tracklist[]`, `cover_image`, `genres`, `styles`, `date_added`, `rating` |
| `collection.fetched`             | info    | `releases`                                                                                                |
| `collection.fetch_requested`     | info    | `signum`                                                                                                  |
| `collection.fetch_failed`        | warning | `error`, `traceback`                                                                                      |
| `collection.release_unavailable` | info    | `release_id`, `status`                                                                                    |
| `collection.additions`           | info    | `added`, `releases[]`                                                                                     |
| `collection.no_additions`        | info    |                                                                                                           |
| `collection.additions_failed`    | warning | `error`, `traceback`                                                                                      |
| `collection.awaiting_new`        | info    | `artist`, `title`                                                                                         |
| `collection.cache_stale`         | warning | `releases`, `error`, `traceback`                                                                          |
| `cache.unwritable`               | warning | `path`, `error`, `traceback`                                                                              |
| `cache.writable`                 | info    | `path`                                                                                                    |

`collection.release` is written once per release per file, the first time an
identification resolves to the release. It holds the tracklist in force, which
sets the timing model, and a Discogs edit or an observed duration changes that
tracklist under album sessions that otherwise look alike. A track lists `work`
where something was learned about it, and a learned or observed duration is in
`duration_ms`. The entry is also everything a replay requires to run the album
session again without reaching Discogs.

### Works

| Kind                    | Level   | Fields                                               |
| ----------------------- | ------- | ---------------------------------------------------- |
| `work.pass`             | info    | `tracks`                                             |
| `work.pass_failed`      | warning | `error`, `traceback`                                 |
| `work.learned`          | debug   | `credit`, `title`, `found`, `unambiguous`, `names[]` |
| `work.learn_failed`     | warning | `credit`, `title`, `error`, `traceback`              |
| `duration.learned`      | debug   | `release_id`, `tracks`, `formats[]`                  |
| `duration.unlearned`    | debug   | `release_id`, `reason`                               |
| `duration.learn_failed` | warning | `release_id`, `error`, `traceback`                   |

`work.learned` is written once per credit and title: `names` is the other names
of the works credited to the artist, in any language, `unambiguous` whether
every work filed under the title is theirs, and `found` false where nothing is
filed under it. `duration.learned` is written when a pressing filed on
MusicBrainz with the same tracklist lends its durations to a release listing
none, and `formats` lists that pressing's formats. `duration.unlearned`'s
`reason` is `no_release` where none is filed under the title and
`tracklist_differs` where none listed the same tracks. A failed title or release
is skipped for the pass, and `work.pass_failed` is the pass itself stopping.

### Events and sinks

| Kind                     | Level | Fields                                                      |
| ------------------------ | ----- | ----------------------------------------------------------- |
| `event.dispatched`       | info  | `event`, `at`                                               |
| `event.track_identified` | info  | `at`, `track_position`, `track_title`, `corrects`           |
| `event.track_ended`      | info  | `at`, `side_ended`, `record_ended`                          |
| `event.playback_ended`   | info  | `at`, `record_ended`, `suggestion_release_id`, `fact_shape` |
| `sink.failed`            | error | `sink`, `phase`, `error`, `traceback`                       |

The `event.*` entries are what the sinks received, and `turntable.transitioned`
is what the turntable concluded. They differ whenever a gap or run-out was held,
so both are recorded. An event with only its name and its moment (a playback
started, a track started) is an `event.dispatched`. An event with more has a
kind of its own.

`corrects` marks an identification that replaced an earlier conclusion rather
than naming the track a track-started event had already been reported for. A
segue the overrun check caught reaches the sinks as one of these and as no
boundary of its own.

### Webhook

| Kind              | Level   | Fields                        |
| ----------------- | ------- | ----------------------------- |
| `webhook.posted`  | debug   | `event`, `attempt`            |
| `webhook.dropped` | warning | `event`, `attempts`           |
| `webhook.failed`  | error   | `event`, `error`, `traceback` |

### E-ink panel

| Kind                 | Level   | Fields                               |
| -------------------- | ------- | ------------------------------------ |
| `eink.unavailable`   | warning | `driver`                             |
| `eink.painted`       | debug   | `screen`, `refresh`, `woke`, `cause` |
| `eink.standing`      | debug   | `screen`, `standing_s`               |
| `eink.night`         | debug   | `resumes_in_s`                       |
| `eink.queued`        | info    | `slot`, `replaced`                   |
| `eink.unqueued`      | info    | `slot`, `reason`                     |
| `eink.slept`         | debug   |                                      |
| `eink.render_failed` | error   | `slot`, `error`, `traceback`         |
| `eink.panel_failed`  | error   | `action`, `error`, `traceback`       |
| `eink.unshaped_text` | warning |                                      |
| `eink.cs_unparkable` | debug   |                                      |
| `eink.close_skipped` | warning | `waited_s`                           |

`eink.painted`'s `refresh` is what the panel drove rather than what was asked
for: a panel woken from sleep, for instance, paints the frame in full. `woke`
records that the panel was asleep before this frame, so the screen blanked to
white before it painted. `cause` records what asked for the paint: `event` for
an event the sinks received, `stop` for the blank painted on shutdown, `request`
for `now-spinning next-screen` or `set-screen`, or one of the sink's own timers
(`grace`, `idle`, `tick`, `anti_burn_in`, `bar_completed`), which run on the
panel's schedule. `eink.standing` follows a screen meant to be read, such as the
end of a side, and records how long the screen stands before the idle rotation
takes over. `eink.night` records the idle rotation standing still for the night,
and how long until it moves. `eink.queued` records a screen queued by
`now-spinning queue-screen` and the one it replaced. `eink.unqueued` records a
queued screen dropped, because it was `canceled`, had `nothing_to_show`, or
`failed` to build or paint. `eink.render_failed`'s `slot` is the idle screen
that could not be built or rendered and was passed over. It is null for any
other paint that failed and is tried again. Each is written once per streak of
failures, a streak per slot.

### Renewals

| Kind               | Level | Fields               |
| ------------------ | ----- | -------------------- |
| `renewal.started`  | info  | `renewable`          |
| `renewal.finished` | info  | `renewable`, `error` |

A renewal asked for by `now-spinning renew`. `error` is null where it succeeded.

### History

| Kind                          | Level | Fields                                           |
| ----------------------------- | ----- | ------------------------------------------------ |
| `history.listen_recorded`     | debug | `path`, `seconds`, `artist`, `title`, `position` |
| `history.listen_corrected`    | info  | `path`, `found`, `artist`, `title`, `position`   |
| `history.fact_recorded`       | debug | `path`, `shape`                                  |
| `history.suggestion_recorded` | debug | `path`, `release_id`                             |
| `history.write_failed`        | error | `write`, `error`, `traceback`                    |

### Suggestions and facts

| Kind                   | Level   | Fields                                                                                        |
| ---------------------- | ------- | --------------------------------------------------------------------------------------------- |
| `suggest.suggested`    | info    | `release_id`, `artist`, `title`, `affinity`, `shared`, `last_played`, `observed`, `held_back` |
| `suggest.nothing`      | debug   |                                                                                               |
| `facts.told`           | info    | `text`, `shape`, `group`, `passed_over`, `last_told`                                          |
| `facts.nothing`        | debug   | `reason`, `shapes`                                                                            |
| `places.unresolved`    | debug   | `company`                                                                                     |
| `places.lookup_failed` | warning | `company`, `error`, `traceback`                                                               |

`facts.told`'s `passed_over` is every other shape that fired, with its group, in
the order the ranking put them, so it records whether another group had a fact
ready when one group was told twice in a row. `last_told` is when the shape was
last told about the record, and is absent for a shape told about it for the
first time.

## Secrets

The `config` on `process.started` omits the secrets, and `identify.request`
records the clip's size and window and never the access key or the signature.

## Appendix: in the code

- `now_spinning/journal/entries.py`: one frozen dataclass per kind, each
  declaring its `kind`, `log_level` and `message()`. `SCHEMA` is the schema
  number. `parse` reads a line back, `time_base_keys` lists the fields on the
  time base, and `Unknown` is what an unrecognised kind parses to.
- `now_spinning/journal/writer.py`: `JournalFile`, the only place a line is
  written and a log line emitted. `hold`, `commit`, `rotate` and `rename` are
  the file mechanics.
- `now_spinning/journal/segments.py`: `JournalSegmenter`, which selects the file
  an entry goes to, names the files and prunes them.
- `now_spinning/journal/__init__.py`: what the rest of the program calls:
  `write`, `write_once`, `playback_began`, `identified`, `unidentified`,
  `playback_ended`, `start`, `configure`, `stop`.
- `now_spinning/journal/reader.py`: `read`, `lines`, `trace`, and `LevelRun`.
- `now_spinning/analyze/audio_signal.py`: `LevelTrace`, which batches and
  coarsens the level entries.
- `now_spinning/example/__init__.py`: the `truth.*` entry kinds an example adds.
- `now_spinning/config.py`: `JournalConfig`.
- `tests/journal/test_journal.py` checks the message style of every kind and
  that no secret reaches a file. `test_segments.py` and `test_reader.py` cover
  the file division and reading.
- `scripts/read_journal.py`: the timeline `scripts/journal` prints.
