# Webhook: the now-playing payload

Every accepted transition POSTs JSON to `[webhook] url`. With
`[webhook] enabled = false` nothing is posted, though the transitions are still
journaled, so the journal shows the pipeline before a receiver exists.

```json
{
  "event": {
    "type": "playing",
    "artist": "…",
    "release_title": "…",
    "discogs_release_id": 123456,
    "side": "A",
    "track_position": "A2",
    "track_index": 2,
    "track_title": "…",
    "play_offset_ms": 45000,
    "duration_ms": 222000,
    "acrid": "…",
    "match_score": 0.93,
    "cover_image": "https://…"
  },
  "previous_event": { "type": "needle_down" },
  "occurred_at": "2026-06-29T21:30:00Z"
}
```

## Fields

Only `playing` events contain track context. In every other state (`idle`,
`needle_down`, `silence`, `run_out_groove`, `stopped`) nothing is playing, so
the `event` is its `type` alone.

`previous_event` is the whole event emitted before this one, so a `stopped`
payload still contains what had been playing. It is `null` on the first event of
a run.

`occurred_at` is wall-clock UTC, taken when the transition fired rather than
when the POST went out.

The payload contains ACR and Discogs metadata only. Streaming platform links and
better artwork are the receiver's job, so the extra network calls stay off the
Pi's loop.

## Delivery

A background task drains the queue and retries with exponential backoff
(`[webhook] max_retries`, `backoff_base_s`), so a slow or failing receiver
never stalls the analysis loop.

`silence` events are held until the gap is confirmed. If the same track resumes,
the quiet passage was never a gap, and neither it nor the resume is sent. If the
gap is confirmed, the held event goes out a few seconds late with its original
`occurred_at`.

Identification runs a few seconds into playback, so the sampled clip is music
rather than the needle drop. A `playing` event may therefore arrive with no
track context. Once identification succeeds, a fresh `playing` event contains
the context filled in, and its `previous_event` is the one with no track
context.

[state-machine.md](state-machine.md) has the transition rules behind each of
these events.
