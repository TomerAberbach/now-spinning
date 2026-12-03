# Analysis

## Layers

- The layers are `audio_signal.py`, `turntable.py`, and `album_session.py`, from
  the bottom up. Each calls the one below and uses only its public API. A layer
  may forward a capability of the layer below, never the object itself. `clip()`
  is the only forward that passes data, so ask before adding another
- Pass down what a lower layer can't determine, such as `SideExpectation`, as a
  parameter. Never have the lower layer read it from the one above
- Keep `AudioSignal.classify` one call, because the noise floor must take the
  level before that level is classified
- Put the moment a held event happened on its `StampedTransition`. Don't add a
  back-dating parameter to `emit`

## Offloaded work

What is playing can change while offloaded work runs, so:

- Give the coroutine copies, and read anything compared against previous state
  when the result is applied
- Anchor anything placed in time to `captured_at`, never to when the reply
  arrived. The reply's round trip would shift every track start and silently
  corrupt every observed duration

## Identifying

- Identify once, then follow the tracklist. Don't add per-block or periodic
  identification
- Keep the limit on which track an answer may name to weak acceptance. A
  confident answer may name any track, because the needle can be moved
- Record nothing against a release until the playhead is settled on it
- Never import `collection/` from `identify/`. The caller supplies `resolve`

## Examples

A change to a threshold or a rule can change an example's `expected.json`.
Review that diff as the effect of the change.
