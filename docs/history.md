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

A journal records how one session was decided, runs to hundreds of kilobytes a
record, and is deleted once `max_sessions` newer ones exist. The history records
what was listened to, costs about 300 bytes a track, and is never pruned. See
[journal.md](./journal.md) for the journals.

## The lines

Each line is one JSON object, and `kind` contains `listen` or `playback`. `v` is
the format version, bumped only when a field changes meaning. A new field is
additive, so read the ones you know and skip the rest.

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
| `ended_at`         | When it stopped, at the gap, the run-out, the lift, or the shutdown                                           |
| `release`          | The Discogs release it was matched to, or null for a track nothing identified                                 |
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

## Reading it

`now_spinning.notify.history.read` answers the two questions the app itself
asks: when each record was last played, and the earliest moment the history
holds anything. How often a record has gone on is counted from its `playback`
lines, never from its `listen` lines: a listen is a track, so counting those
answers how many tracks a record has as much as how often anyone puts it on.
That second one is what a record with no line of its own is measured against,
since such a record was not necessarily never played. It was played where
nothing was watching, or not at all, and the history cannot tell those apart.
Two `playback` lines within an hour of each other are one play, because a
playback is a side and a record played through is every side of it.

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
line is appended and fsynced, so the worst case is a final line that fails to
parse. Skip it and everything before it is intact.

## Corrections

An identification can arrive after its track is on disk: a collection that grew
into a record it failed to recognize, an arbitration that came back late. Where
the moment being identified falls inside a track already written, the sink
rewrites that line through a temporary file renamed over the original, and sets
`corrected`. So a line can change after it is written, though only the most
recent one, and only until the next track ends.
