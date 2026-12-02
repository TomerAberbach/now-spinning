# Webhook

The webhook reports what the turntable is doing to a server of your own. Every
playback event is POSTed as JSON to the URL in `[webhook] url`, in the order it
happened, so a receiver can show it on a screen of its own, keep its own
history, or forward it to a streaming service. Turn it on with
`[webhook] enabled`. With it off nothing is posted, though the events are still
written to the [journal](journal.md), so the journal shows what a receiver would
get. The durations, facts and suggestions an event carries are explained in
[durations](durations.md), [facts](facts.md) and [suggestions](suggestions.md).

## The events

A playback event describes what happened to the record, never what the audio
signal, the layer that measures the sound, classified on the way there. In an
ordinary side each event follows the one before it, and `track_ended` is
followed by the next track's `track_started`.

| `type`             | What it means                                                                                                                                                                                                             |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `playback_started` | The needle went down, or music followed a settled run-out. Nothing is known about the record yet.                                                                                                                         |
| `track_started`    | Music began. It contains no track fields, because nothing has identified the track yet.                                                                                                                                   |
| `track_identified` | What the track is. It contains the track fields below.                                                                                                                                                                    |
| `track_ended`      | A settled gap, the silence between two tracks, or the run-out, the silence at the end of the side. It contains `"side_ended": true` when the side is over, and `"record_ended": true` when that side finished the record. |
| `playback_ended`   | The needle lifted, or the side ran out and then the groove settled or music followed.                                                                                                                                     |

A clip, an excerpt of the music a few seconds in, is sent to the identifier, the
service asked what is playing, so `track_started` arrives first and
`track_identified` follows once the answer is in. A track nothing identifies
gets no `track_identified`.

`track_identified` means the track is determined. That happens when the
identifier names it, and also when the playhead, the tracked position within the
side, advances onto the next track of a tracklist it already holds, the common
path at a track boundary. The `fingerprint_id` field distinguishes the two: it
is null when the tracklist supplied the track.

## The payload

```json
{
  "event": {
    "type": "track_identified",
    "artist": "Muse",
    "release_title": "Absolution",
    "discogs_release_id": 123456,
    "side": "A",
    "track_position": "A2",
    "track_index": 2,
    "track_title": "Apocalypse Please",
    "play_offset_ms": 45000,
    "duration_ms": 252000,
    "fingerprint_id": "…",
    "similarity": 0.93,
    "settled": true,
    "cover_image": "https://…",
    "next_track": {
      "side": "A",
      "track_position": "A3",
      "track_index": 3,
      "track_title": "Time Is Running Out",
      "duration_ms": 236000
    }
  },
  "previous_event": { "type": "track_started" },
  "occurred_at": "2026-06-29T21:30:00Z"
}
```

`previous_event` is the whole event posted before it, so a `playback_ended`
payload still contains what had been playing. It is null on the first event of a
process. `occurred_at` is the UTC wall-clock instant the event happened, which
can be earlier than the POST.

Only `track_identified` contains track fields, and `corrects` where it applies.
Every other event is its `type` alone, plus `side_ended`, `record_ended`, `fact`
or `suggestion` where they apply. `side_ended`, `corrects` and `record_ended`
are present only when true. A `track_identified` always contains `settled`.

| Field                                                          | Meaning                                                                                                                                                  |
| -------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `artist`, `release_title`, `discogs_release_id`, `cover_image` | The release in your Discogs collection. `artist` is null for a compilation, and `cover_image` is Discogs' URL, or null.                                  |
| `side`                                                         | The side, or an empty string on a tracklist numbered straight through.                                                                                   |
| `track_position`, `track_index`, `track_title`                 | The track's position as printed (`A2`), its index in the tracklist, and its title.                                                                       |
| `duration_ms`                                                  | The track's length: published, observed, seeded or learned. Null where the track has none.                                                               |
| `play_offset_ms`                                               | How far into the track the playhead is. It runs past `duration_ms` when the playhead has overrun a boundary it missed, so clamp it before drawing a bar. |
| `fingerprint_id`                                               | The identifier's id for the identification, the track it named, or null when the tracklist supplied the track.                                           |
| `similarity`                                                   | How closely the identified title agreed with the tracklist's, 0 to 1. Null with a null `fingerprint_id`.                                                 |
| `settled`                                                      | False while another record in the collection could equally be the one playing.                                                                           |
| `next_track`                                                   | The track the tracklist lists next, with the same track fields, or null when there is none. It may be on the other side, and `side` shows which.         |
| `corrects`                                                     | This event replaces the track reported before it.                                                                                                        |

The payload contains the identifier's and Discogs' metadata only. Streaming
links and better artwork are the receiver's job, so the extra network calls stay
off the Pi.

### Corrections

One event breaks the ordinary sequence, and it contains `"corrects": true`. A
re-identification can arrive at a different track than the `track_started`
before it reported, with a start time in the past: a
[segue](https://en.wikipedia.org/wiki/Segue) that never appeared in the levels,
a resume (music returning after silence) the identifier arbitrated late, or a
record the collection grew to contain after the track began. A receiver keeping
a history must replace the track it recorded rather than append a new one. The
track's start is `occurred_at` minus `play_offset_ms`.

### A second `track_identified` for the same track

A `track_identified` can arrive for the track already reported, without
`corrects`. It contains the same track at the same start, and adds what was
learned since: a `duration_ms` where the release published none or one the track
played past, or a `fingerprint_id` where the tracklist had supplied the track. A
receiver keeping a history replaces the entry it has rather than appending
another.

### A record in doubt

`settled` is false while two pressings in the collection could equally be the
one playing: the same performance on two records the identifier cannot
distinguish. The track fields then contain the likelier one, and a later
`track_identified` with `"corrects": true` contains what settled it, at the same
track or another. A receiver keeping a history holds the entry back or marks it
until then, because the release id it has may be the other pressing's. A
`playback_ended` for a record still in doubt contains neither `fact` nor
`suggestion`.

## Endings

A `playback_ended` records how the playback ended.

| How it ended                                 | Ending        | What the event contains                                                                        |
| -------------------------------------------- | ------------- | ---------------------------------------------------------------------------------------------- |
| The needle lifted mid-side                   | Lifted        | Its `type` alone                                                                               |
| The side played out and another follows      | Side ending   | `fact` where `[facts]` is on, and `suggestion` where `[suggest]` is on                         |
| The side that finished the record played out | Record ending | `"record_ended": true`, `fact` where `[facts]` is on, and `suggestion` where `[suggest]` is on |

Only the tracklist distinguishes a flipped side from a finished record, so a
record nothing identified ends no record.

On the way to the receiver an ending is enriched: a fact where `[facts]` is on,
and a suggestion where `[suggest]` is on. Each is looked up when the ending
happens, and the events after the ending wait behind it, so the order holds. A
lookup that fails costs the field alone. An ending whose history could not be
read, or whose lookups are still running thirty seconds on, goes out with
neither field.

A side ending, flipped or finished, may contain a `fact`, a sentence about the
record that the sleeve could not have told you.

```json
{
  "type": "playback_ended",
  "fact": {
    "text": "Side B holds the longest track on the album, at 17:29",
    "shape": "long_track_ahead",
    "group": "ahead"
  }
}
```

`text` is the sentence, `shape` the kind of sentence it is, and `group` what it
is about, so a receiver can distinguish the kinds without parsing the sentence.

A side ending, flipped or finished, may contain a `suggestion` as well: the
record to put on after this one.

```json
{
  "type": "playback_ended",
  "record_ended": true,
  "suggestion": {
    "artist": "Chet Baker",
    "title": "Chet Baker Sings",
    "discogs_release_id": 2,
    "cover_image": null,
    "shared": ["Cool Jazz", "Jazz"]
  }
}
```

`shared` is what the suggestion has in common with the record that just played,
and is empty for one suggested on the history alone.

## Held events

A `track_ended` from a gap is held until what follows settles the gap.

| What follows the gap                                         | What is sent                                                                                                       |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------ |
| Music resuming on the same track                             | Nothing. The silence was a rest inside the track, so neither the ending nor the `track_started` after it goes out. |
| The next track beginning, the needle lifting, or the run-out | The gap is settled, and the held events go out a few seconds late with their original `occurred_at`.               |

A `track_ended` reached through the run-out is held about twelve seconds longer,
because a last track's quiet fade can dip into the run-out and straight back
out.

`side_ended` records that the side ran out rather than that playback stopped. It
is true where the side's last track had reached its end when the silence began,
and after a settled run-out regardless of the playhead, because the needle
reaches the run-out only by playing off the last track. `record_ended` on a
`track_ended` is true where the side that ended was the record's last, and the
`playback_ended` after it agrees. A record nothing identified has no tracklist
to place the needle in, so only a settled run-out ends one of its sides, and its
`playback_ended` is then its `type` alone.

A run-out changes nothing about a `track_ended` already sent. When the
identifier is given up on during the silence, the `track_ended` goes out before
the run-out. If it lacks `side_ended`, the `playback_ended` after it is its
`type` alone, as for a lift.

## Delivery

Events queue in the order they happened, and a background task posts them one at
a time, so a slow or failing receiver never stalls the analysis. For each event:

1. The POST waits `timeout_s` for a response.
2. After a transport error, a 5xx, a 408 or a 429, the POST is attempted again,
   up to `max_attempts` in all. The wait between attempts starts at
   `backoff_base_s` and doubles each time.
3. Any other 4xx drops the event at once, because the receiver refused the
   payload itself and another attempt would send the same one.
4. An event that fails every attempt is dropped, and the events after it go out.

On shutdown the queue has what is left of a thirty-second budget shared with the
dispatcher's own queue. Whatever is still queued past that is lost, and the
journal records an `offload.timed_out` for the webhook.

## Appendix: in the code

- `now_spinning/playback.py`: the event and snapshot types, the vocabulary the
  analysis produces and the sinks consume.
- `now_spinning/analyze/playback_reporter.py`: turns turntable transitions into
  events and stamps `occurred_at`. `now_spinning/analyze/holds.py` holds a gap
  and a run-out until each settles.
- `now_spinning/notify/sinks.py`: the dispatcher that queues events and hands
  each to every sink. `now_spinning/notify/endings.py`: the enrichment of an
  ending with a fact and a suggestion.
- `now_spinning/notify/webhook.py`: the payload and the delivery.
- Config: `WebhookConfig` in `now_spinning/config.py`, `[webhook]` in
  `now_spinning/templates/config.toml`.
- Journal entry kinds: `event.dispatched`, `event.track_identified`,
  `event.track_ended`, `event.playback_ended`, `webhook.posted`,
  `webhook.dropped`, `webhook.failed`, `sink.failed`, `offload.timed_out`,
  `gap.*`, `run_out.*`.
- Tests: `tests/notify/test_webhook.py`, `tests/notify/test_sinks.py`,
  `tests/notify/test_endings.py`, `tests/analyze/test_playback_reporter.py`.
