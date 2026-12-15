# Using the data

Your own code can read what is playing from the [webhook](#webhook), and
everything you have listened to from the [history](#history). Those two formats
are stable. The Python modules and the output of `now-spinning watch` can change
in any release.

## Webhook

Set `[webhook] enabled = true` and a `url`, and each event is sent there as a
JSON `POST`, in order:

| `type`             | When it is sent                                                             |
| ------------------ | --------------------------------------------------------------------------- |
| `playback_started` | The needle went down                                                        |
| `track_started`    | Music began. The track is not known yet                                     |
| `track_identified` | The track is known. This is never sent for a track that can't be identified |
| `track_ended`      | The track ended                                                             |
| `playback_ended`   | The side ended, or the needle was lifted                                    |

```json
{
  "v": 1,
  "event": {
    "type": "track_identified",
    "release": {
      "discogs_id": 123456,
      "artist": "Muse",
      "title": "Absolution",
      "cover_image": "https://…"
    },
    "track": {
      "side": "A",
      "position": "A2",
      "index": 2,
      "title": "Apocalypse Please",
      "duration_ms": 252000
    },
    "next_track": {
      "side": "A",
      "position": "A3",
      "index": 3,
      "title": "Time Is Running Out",
      "duration_ms": 236000
    },
    "play_offset_ms": 45000,
    "acrcloud_id": "…",
    "title_similarity": 0.93,
    "settled": true,
    "corrects": false
  },
  "previous_event": { "type": "track_started" },
  "occurred_at": "2026-06-29T21:30:00Z"
}
```

`occurred_at` is when the event happened, in UTC. It can be earlier than when
the event was sent, because a silence is reported only once it is clear whether
the track ended. `previous_event` is the event sent before this one, or null for
the first.

New fields can appear at any time. The format version `v` changes only when an
existing field changes meaning.

### `track_identified`

| Field                 | Meaning                                                                                                                |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| `release.artist`      | The release's artist, or null for a compilation                                                                        |
| `release.cover_image` | The cover's URL on Discogs, or null                                                                                    |
| `track.side`          | The side, or an empty string if the tracklist has no sides                                                             |
| `track.index`         | The track's place in the whole tracklist, counted from 1 across every side                                             |
| `track.duration_ms`   | The track's duration, or null if unknown                                                                               |
| `next_track`          | The next track on the tracklist, which may be on another side, or null if there is none                                |
| `play_offset_ms`      | How far into the track the needle is. It can run past `track.duration_ms`                                              |
| `acrcloud_id`         | ACRCloud's ID for the track, or null if the track was worked out from the tracklist, or is a later part of a medley    |
| `title_similarity`    | How closely ACRCloud's title matches the tracklist's, from 0 to 1. Null if the track was worked out from the tracklist |
| `settled`             | False while another record you own could equally be the one playing                                                    |
| `corrects`            | True if this replaces the track reported before it                                                                     |

If you store what was played:

- Replace the last track when `corrects` is true.
- Replace the last track when the same track is reported again. The new event
  adds details, such as a duration.
- Wait for `settled` before relying on the release.
- Work out when the track started as `occurred_at` minus `play_offset_ms`.

### Endings

`ended_side` and `ended_record` are always present. `fact` and `suggestion` are
present only when there is one:

| Field          | On                              | Meaning                            |
| -------------- | ------------------------------- | ---------------------------------- |
| `ended_side`   | `track_ended`, `playback_ended` | True if the side played to its end |
| `ended_record` | `track_ended`, `playback_ended` | True if the record is over         |
| `fact`         | `playback_ended`                | A fact about the record            |
| `suggestion`   | `playback_ended`                | A record to put on next            |

```json
{
  "type": "playback_ended",
  "ended_side": true,
  "ended_record": true,
  "fact": {
    "text": "Recorded at Van Gelder Studio",
    "shape": "studio",
    "group": "record"
  },
  "suggestion": {
    "release": {
      "discogs_id": 2,
      "artist": "Chet Baker",
      "title": "Chet Baker Sings",
      "cover_image": null
    },
    "shared": ["Cool Jazz", "Jazz"]
  }
}
```

`shape` and `group` classify the fact. Their values can be added to, renamed, or
removed in any release. `shared` is the genres and styles that the suggestion
has in common with the record that ended.

### Delivery

An event is sent again after a network error or a 408, 429, or 5xx response, up
to `[webhook] max_attempts` times in all. After that, or after a redirect or any
other 4xx response, it is dropped.

## History

With `[history] enabled`, what you listen to is written to `history/`, one
[JSON Lines](https://jsonlines.org) file per month, such as `2026-08.jsonl`.
These files are never deleted, and they can't be recreated, so
[back them up](setup.md#backing-up).

Every line has a `kind`, a format version `v`, a `started_at` time in UTC, and
the `release` it is about. New fields can appear at any time. `v` changes only
when an existing field changes meaning.

### `listen`

One track played:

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
  "title_similarity": 0.94,
  "corrected": false,
  "ended_side": false,
  "identified_as": null
}
```

| Field              | Meaning                                                                                                                      |
| ------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| `release`, `track` | What played, or null if it could not be identified or could equally have been another record                                 |
| `anchored_by`      | `fingerprint` if ACRCloud named the track, `tracklist` if it was worked out from the tracklist. Null when `track` is         |
| `title_similarity` | How closely ACRCloud's title matches the tracklist's, from 0 to 1. Null if there was none to compare                         |
| `corrected`        | True if the track's start or name was worked out late                                                                        |
| `ended_side`       | True if the track played to the end of the side                                                                              |
| `identified_as`    | The `artist`, `title`, and `duration_ms` ACRCloud gave, if none of your records had the track when it played. Null otherwise |

### `playback`

One side played, from needle down to needle up. It is written even when nothing
was identified:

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

`release` and `side` are null for the same reasons as a listen's `release`.
`listens` is the number of `listen` lines for the side. `ended_side` is false if
the needle was lifted early.

A side played before its record was in your collection is named once you add the
record, if you do within 30 days. Its `playback` and `listen` lines are then
rewritten, and each `listen` line's `corrected` is true.

### `suggestion` and `fact`

What was suggested or told when a side ended. A `suggestion` line has the
suggested record as `release` and the record that ended as `after`. A `fact`
line has the same `fact` object as the webhook.

### Reading it

- Count how often a record was played from `playback` lines. Treat sides of one
  record played within an hour of each other as one play.
- Tracks cut short are included. Compare `ended_at - started_at` with
  `track.duration_ms` to leave them out.
- Group by `release.discogs_id`, because two pressings can share a title.
- Skip a line that isn't valid JSON. Losing power can cut one short.
