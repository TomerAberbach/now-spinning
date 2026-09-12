# The listening history

What was played, kept for good, in the format the analytics read. A line per
track, appended to a file per month:

```
history/2026-07.jsonl
history/2026-08.jsonl
```

Turn it on with `[history] enabled` in `config.toml`. `dir` is resolved against
the config file's directory like every other path, so the history is written
beside the caches and the journals.

A journal records how one album session was decided, runs to hundreds of
kilobytes a record, and is deleted once `max_sessions` newer ones exist. The
history records what was listened to, costs about 300 bytes a track, and is
never pruned. See [journal.md](./journal.md) for the journals.

## The lines

Each line is one JSON object, and `kind` contains `listen`, `playback`,
`suggestion` or `fact`. `v` is the format version, bumped only when a field
changes meaning. A new field is additive, so read the ones you know and skip the
rest. Every kind contains `started_at` and `release`, so a reader that wants
only when each record came up can read those two and ignore the kind.

### `listen`

One track played.

```json
{
  "v": 1,
  "kind": "listen",
  "started_at": "2026-08-08T20:14:03.512000Z",
  "ended_at": "2026-08-08T20:17:41.902000Z",
  "release": {
    "discogs_id": 12345,
    "artist": "Talk Talk",
    "title": "Spirit of Eden"
  },
  "track": {
    "side": "A",
    "position": "A2",
    "index": 1,
    "title": "Eden",
    "duration_ms": 380000
  },
  "anchored_by": "fingerprint",
  "match_similarity": 94.0,
  "corrected": false,
  "ended_side": false
}
```

| Field              | Meaning                                                                                                       |
| ------------------ | ------------------------------------------------------------------------------------------------------------- |
| `started_at`       | When the track began, anchored to the fingerprint's own measurement where there was one                       |
| `ended_at`         | When it stopped, at the gap, the run-out, the lift, or the wall-clock instant the process was stopped at      |
| `release`          | The Discogs release it was matched to, or null for a track nothing identified or nothing settled              |
| `track`            | Its place in the tracklist, and the duration the release publishes, or null alongside a null `release`        |
| `anchored_by`      | `fingerprint` where the identifier confirmed the track, `tracklist` where the local playhead advanced onto it |
| `match_similarity` | How close the fuzzy match was, 0-100                                                                          |
| `corrected`        | The start came from a re-identification rather than from a detected gap: a missed segue, or an arbitration    |
| `ended_side`       | This was the side's last track, played out                                                                    |

### `playback`

One side, from the needle drop to the return to idle. It is written even when
nothing on the record could be identified, the case a `listen` cannot cover.

```json
{
  "v": 1,
  "kind": "playback",
  "started_at": "2026-08-08T20:13:58.104000Z",
  "ended_at": "2026-08-08T20:41:12.660000Z",
  "release": {
    "discogs_id": 12345,
    "artist": "Talk Talk",
    "title": "Spirit of Eden"
  },
  "side": "A",
  "listens": 6,
  "ended_side": true
}
```

### `suggestion`

What was suggested to play next when a record ended, beside the record it
followed (see [recommend.md](./recommend.md)). `after` is null for a record the
collection no longer holds.

```json
{
  "v": 1,
  "kind": "suggestion",
  "started_at": "2026-08-08T20:41:12.660000Z",
  "release": { "discogs_id": 2, "artist": "Chet Baker", "title": "Chet Baker Sings" },
  "after": { "discogs_id": 12345, "artist": "Talk Talk", "title": "Spirit of Eden" }
}
```

### `fact`

What was said about a record when a side of it ended (see
[facts.md](./facts.md)). `shape` and `group` are what the ranking reads back, so
a sentence already said about a record is held behind the rest.

```json
{
  "v": 1,
  "kind": "fact",
  "started_at": "2026-08-08T20:41:12.660000Z",
  "release": { "discogs_id": 12345, "artist": "Talk Talk", "title": "Spirit of Eden" },
  "fact": {
    "text": "Side B holds the longest track on the record, at 17:29",
    "shape": "long_track_ahead",
    "group": "ahead"
  }
}
```

## Reading it

`now_spinning.history.read` answers the two questions the app itself asks: when
each record was last played, and the earliest moment the history holds anything.
How often a record has gone on is counted from its `playback` lines, never from
its `listen` lines: a listen is a track, so counting those answers how many
tracks a record has as much as how often anyone puts it on. That second one is
what a record with no line of its own is measured against, since such a record
was not necessarily never played. It was played where nothing was watching, or
not at all, and the history cannot tell those apart. Two `playback` lines within
an hour of each other are one play, because a playback is a side and a record
played through is every side of it.

**Decide what counts as a listen yourself.** A line records how long the track
ran and the duration the release publishes, and no more. A track cut short and
one played out are both there, so filter on `ended_at - started_at` against
`track.duration_ms` at whatever fraction you choose. A threshold applied at
write time would be wrong for every session already written.

**A `fingerprint` line is the confirmed one.** The identifier matched that
track. A `tracklist` line is the playhead advancing through a release it was
seeded into. That is right where the side played straight through, and wrong
where the needle was moved by hand.

**Group by `release.discogs_id`, not by title.** Two pressings of a record share
a title.

**Expect a torn last line.** The Pi loses power when its plug is pulled. Each
line is appended and fsynced, and a new month's file is fsynced into its
directory, so the worst case is a final line that fails to parse. Skip it and
everything before it is intact.

The lines are written on a task of the sink's own, so the analysis never waits
on the SD card. A stop flushes what is queued within the shutdown budget, and
ends the track and the side still playing at the instant of the stop.

## A record in doubt

One recording pressed on two records that are both in the collection gives the
match nothing to choose with, so the playhead holds both readings until a track
only one of them has settles it. A `listen` written while the two are still in
doubt names neither: `release` and `track` are null, as for a track nothing
identified, and a `playback` closed in doubt names no release either. Once the
readings settle, the settled identification reaches the sink as a correction and
names the track, in place where its line is on disk and in memory where it is
still playing. A record that never settles is written as played and unnamed.

## Corrections

An identification can arrive after its track is on disk: a collection that grew
into a record it failed to recognize, an arbitration that came back late. Where
the moment being identified falls inside a track already written, the sink
rewrites that line through a temporary file renamed over the original, and sets
`corrected`. So a line can change after it is written, though only the most
recent one, and only until the next track ends. Where the moment falls at or
before the start of the track still playing, that track was never played: the
identification replaces it rather than ending it, and its start reaches no
further back than the end of the line before it.
