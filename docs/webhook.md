# Webhook: the now-playing payload

Every playback event POSTs JSON to `[webhook] url`. With
`[webhook] enabled = false` nothing is posted, though the events are still
journaled, so the journal shows the pipeline before a receiver exists.

```json
{
  "event": {
    "type": "track_identified",
    "artist": "…",
    "release_title": "…",
    "discogs_release_id": 123456,
    "side": "A",
    "track_position": "A2",
    "track_index": 2,
    "track_title": "…",
    "play_offset_ms": 45000,
    "duration_ms": 222000,
    "fingerprint_id": "…",
    "match_similarity": 0.93,
    "settled": true,
    "cover_image": "https://…",
    "next_track": {
      "side": "A",
      "track_position": "A3",
      "track_index": 3,
      "track_title": "…",
      "duration_ms": 380000
    }
  },
  "previous_event": { "type": "track_started" },
  "occurred_at": "2026-06-29T21:30:00Z"
}
```

## The events

These describe what happened to the record, not what the level detector measured
on the way there. In an ordinary side each follows the one before it:

| `type`             | What it means                                                                |
| ------------------ | ---------------------------------------------------------------------------- |
| `playback_started` | A needle went down. Nothing is known about the record yet.                   |
| `track_started`    | A track began. Contains no track fields: at this point nothing is known.     |
| `track_identified` | What the track is. Contains the fields above.                                |
| `track_ended`      | A confirmed gap, or the run-out. `"side_ended": true` when the side is over. |
| `playback_ended`   | The needle lifted, or the side ran out and nothing followed.                 |

`track_identified` means the track is determined, not that a fingerprint came
back. A playhead advancing onto the next track of a tracklist it already has
determines it just as well, and is the common path at a boundary.
`fingerprint_id` tells them apart: null when the tracklist supplied the track
and no fingerprint confirmed it.

A second `track_identified` can arrive for the track already reported, without
`corrects`. It names the same track at the same start, and adds a `duration_ms`
the release published no value for and a fingerprint supplied. A receiver
keeping a play history updates the entry it has rather than appending another.

`settled` is false while two pressings in the collection could equally be the
one playing: the same recording on two records the identifier cannot tell apart.
The track fields then name the likeliest, and a later `track_identified` with
`"corrects": true` names what settled it, at the same track or another. A
receiver keeping a play history holds the entry back or marks it until then,
because the release id it has may be the other pressing's. A `playback_ended`
for a record still in doubt includes neither `fact` nor `suggestion`.

One event breaks the sequence, and it contains `"corrects": true`. A
re-identification can arrive at a different track than the `track_started`
before it, with a start time in the past: a segue that never appeared in the
levels, an arbitration that came back late, or a record the collection only just
grew to contain. A receiver keeping a play history must replace the track it
recorded rather than append a new one.

A `playback_ended` that finished the whole record contains
`"record_ended": true`, and `suggestion` where suggesting one is turned on:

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

`record_ended` is what separates a record played from a side flipped: a needle
lifted after side A ends a playback like any other. Only the tracklist tells
them apart, so a record nothing identified never ends one. `shared` is what the
suggestion has in common with the record that just played, and is empty for one
suggested on the history alone. See [recommend.md](./recommend.md).

A `playback_ended` that ended a side, flipped or finished, may contain a `fact`,
where offering one is turned on. A needle lifted mid-side includes none:

```json
{
  "type": "playback_ended",
  "fact": {
    "text": "Side B holds the longest track on the record, at 17:29",
    "shape": "long_track_ahead",
    "group": "ahead"
  }
}
```

`text` is the sentence itself, `shape` names the rule that wrote it, and `group`
what it is about, so a receiver can tell one kind from another without parsing
the sentence. Unlike `suggestion` this rides on every ending rather than on the
record's last, because the side ahead is most of what there is to say and only a
side that will be flipped has one. See [facts.md](./facts.md).

## Fields

Only `track_identified` contains track fields. Every other event is its `type`
alone, plus `side_ended`, `corrects`, `record_ended` or `fact` where they apply.

`play_offset_ms` is how far into the track the playhead is, and runs past
`duration_ms` when the playhead has overrun a boundary it missed. A receiver
drawing a bar clamps it.

`next_track` is what the tracklist says follows the current track, or `null`
when nothing does. It may sit on the other side of the record; `side` says so.

`previous_event` is the whole event emitted before this one, so a
`playback_ended` payload still contains what had been playing. It is `null` on
the first event of a process.

`occurred_at` is wall-clock UTC, taken when the event fired rather than when the
POST went out.

The payload contains the identifier's and Discogs' metadata only. Streaming
platform links and better artwork are the receiver's job, so the extra network
calls stay off the Pi's loop.

## Delivery

A background task drains the queue and retries with exponential backoff
(`[webhook] max_retries`, `backoff_base_s`), so a slow or failing receiver never
stalls the analysis loop. A retry answers a transport error alone. An error
nothing retries costs that one event, journaled as `webhook.failed`, and the
events after it go out.

`track_ended` is held until the gap that suggested it is confirmed. If the same
track resumes, the quiet passage was never a gap, and neither the ending nor the
start after it is sent. If the gap is confirmed, the held events go out a few
seconds late with their original `occurred_at`. An ending reached through the
run-out is held longer still, because a last track's quiet fade can blip into
the run-out and straight back out.

`side_ended` says the side ran out, not that playback stopped: it follows the
playhead, and is true where the side's last track had reached its end. A needle
lifted mid-side ends a track and nothing more. A record nothing identified has
no tracklist to place the needle in, so its sides never end. A confirmed run-out
makes it true as well, whatever the playhead said when the quiet began, because
the needle reaches the run-out by playing off the last track and a duration
running long leaves the playhead short of that track's end.

Identification runs a few seconds into playback, so the captured clip is music
rather than the needle drop. A `track_started` therefore arrives before the
track can be identified, and `track_identified` follows once it is. On a track
nothing ever identifies, it never follows at all.

[state-machine.md](state-machine.md) has the detection rules these events are
drawn from.
