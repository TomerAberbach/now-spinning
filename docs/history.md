# The listening history

The history records what was listened to: a line per track played, appended to a
file per month, and never pruned. It is the file your own analytics read, and
what [suggestions](suggestions.md) and [facts](facts.md) rank against. Turn it
on with `[history] enabled`.

```
history/2026-07.jsonl
history/2026-08.jsonl
```

`[history] dir` is resolved against the config file's directory, so the history
is written beside the caches and the journals. A line goes to the month its
`started_at` falls in. A [journal](journal.md) records how one album session,
the playing of one record, was decided and is deleted once enough newer ones
exist. The history costs about 300 bytes a track and is kept for good.

## The lines

Each line is one JSON object. `kind` is `listen`, `playback`, `suggestion` or
`fact`. `v` is the format version, and moves only when an existing field changes
meaning. A new field is additive, so read the fields you know and skip the rest.
Every kind contains `started_at` and `release`, so a reader that needs only when
each record came up reads those and ignores the kind. Every instant is UTC.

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
    "index": 2,
    "title": "Eden",
    "duration_ms": 380000
  },
  "anchored_by": "fingerprint",
  "similarity": 0.94,
  "corrected": false,
  "ended_side": false
}
```

| Field         | Meaning                                                                                                                                                                                                |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `started_at`  | When the track began. Where a [fingerprint](https://en.wikipedia.org/wiki/Acoustic_fingerprint) measured it, that measurement.                                                                         |
| `ended_at`    | When it stopped: the gap, the run-out, the lift, or the instant the process was stopped at.                                                                                                            |
| `release`     | The Discogs release, or null for a track nothing identified or nothing settled. Its `artist` is null for a compilation.                                                                                |
| `track`       | Its place in the tracklist and the track's duration, or null beside a null `release`.                                                                                                                  |
| `anchored_by` | `fingerprint` where the identifier, the service asked what is playing, confirmed the track. `tracklist` where the playhead, the tracked position within the side, advanced onto it from the tracklist. |
| `similarity`  | How closely the identified title agreed with the tracklist's, 0 to 1.                                                                                                                                  |
| `corrected`   | The start came from a re-identification rather than a detected gap: a missed [segue](https://en.wikipedia.org/wiki/Segue), or a late arbitration. Also set on a line named after it was written.       |
| `ended_side`  | This was the side's last track, played out.                                                                                                                                                            |

### `playback`

One side, from the needle drop to the return to idle. It is written even when
nothing on the record was identified, the case a `listen` cannot cover.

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

| Field             | Meaning                                                                 |
| ----------------- | ----------------------------------------------------------------------- |
| `listens`         | How many `listen` lines the side produced.                              |
| `ended_side`      | The side played out rather than being lifted.                           |
| `release`, `side` | The Discogs release and the side, or null where nothing was identified. |

### `suggestion`

The suggestion made when a side ended, beside the record it followed. `after`
may be null, because earlier versions wrote null where the collection no longer
held the record that ended.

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

The fact told about a record when a side of it ended. The ranking reads `shape`
and `group` back, so a sentence already told about a record is held behind the
rest.

```json
{
  "v": 1,
  "kind": "fact",
  "started_at": "2026-08-08T20:41:12.660000Z",
  "release": { "discogs_id": 12345, "artist": "Talk Talk", "title": "Spirit of Eden" },
  "fact": {
    "text": "Side B holds the longest track on the album, at 17:29",
    "shape": "long_track_ahead",
    "group": "ahead"
  }
}
```

## How a listen is written

A `listen` opens when music begins and closes when the track ends, and the line
is written at the close.

**The start.** A fingerprint measures how far into the track its clip was taken,
so a track it identifies starts before the answer arrived. The tracklist
supplies a start only where nothing measured one, and never moves a start a
fingerprint measured. A track nothing identified starts where its music did,
faint intro included. No start reaches back past the end of the line written
before it.

**A missed segue.** An identification for a different track, arriving while one
is open, ends the open track where the new one is measured to have started and
opens the new one there, marked `corrected`. Where the new track is measured to
have started before the open one did, the open one was never played, and the new
one replaces it.

**The shutdown.** Stopping the process ends the track and the side still playing
at the instant of the stop, or at the last event where that came later, with
`ended_side` false.

## A record in doubt

One performance pressed on two records in the collection leaves nothing to
choose between them, so the playhead holds both readings, one per record it
could be, until a track only one of them has settles it. A `listen` written
while the two are in doubt contains neither: `release` and `track` are null, as
for a track nothing identified, and a `playback` closed in doubt contains no
release either. Once the readings settle, the settled identification reaches the
history as a correction, and the track is named in place. A record that never
settles is written as played and unnamed.

## Corrections

An identification can arrive after its track is on disk: a collection that grew
to contain a record it failed to recognize, or an arbitration that came back
late. Where the moment identified falls inside the track last written, that line
is rewritten with the release and track, and `corrected` set.

A side can also be named late. Where a side's first tracks went unidentified and
a later one is identified, the lines written since the needle drop are named
after the tracks before it, and `corrected` is set. They are named only where
there is one line per track, none has a name, and the duration listed for each
track falls within ten seconds of the time from the line's start to its end, or
to the next track's start. One line that fails leaves them all unnamed. They
lose their names again if another record is identified before the track playing
ends.

## Reading it

**Count plays from `playback` lines, never from `listen` lines.** A listen is a
track, so counting listens answers how many tracks a record has as much as how
often it went on. Two `playback` lines within an hour of each other are one
play, because a flip takes a minute and a record played through is every side of
it.

**A record with no line may have been played before the history began.** The
earliest `started_at` in the history is what such a record is measured against.

**Decide what counts as a listen yourself.** A line records how long the track
ran and the track's duration, and no more. A track cut short and one played out
are both there, so filter on `ended_at - started_at` against `track.duration_ms`
at whatever fraction you choose. A threshold applied at write time would be
wrong for every listen already written.

**A `fingerprint` line is the confirmed one.** The identifier named that track.
A `tracklist` line is the playhead advancing through the tracklist of a release
an earlier identification placed it in. That is right where the side played
straight through, and wrong where the needle was moved by hand.

**Group by `release.discogs_id`.** Two pressings of a record share a title.

**Expect a torn line.** The Pi loses power when its plug is pulled. Each line is
flushed to disk before the next, so the worst case is a line that fails to
parse. The next line written starts on a line of its own, so the torn one can
end up anywhere in the file. Skip it, and everything around it is intact.

## Appendix: in the code

- `now_spinning/history/`: each line kind written and parsed (`lines.py`), the
  values a listen and a playback are written from (`listens.py`), the durable
  append and the line replacement (`files.py`), and the reader that counts plays
  from heard tracks (`reader.py`, `playback.SAME_PLAY`, `HEARD_SHARE`,
  `HEARD_AFTER_AT_MOST`, `HEARD_SHORTEST`) and which side each listen was on
  (`sides.py`).
- `now_spinning/notify/history.py`: the sink, the only writer of the history
  directory, and the bookkeeping that turns events into lines (`HistoryTally`),
  the `suggestion` and `fact` lines among them.
- Config: `HistoryConfig` in `now_spinning/config.py`, `[history]` in
  `now_spinning/templates/config.toml`.
- Journal entry kinds: `history.listen_recorded`, `history.listen_corrected`,
  `history.fact_recorded`, `history.suggestion_recorded`,
  `history.write_failed`.
- Tests: `tests/notify/test_history.py`, `tests/history/test_reader.py`,
  `tests/history/test_lines.py`.
