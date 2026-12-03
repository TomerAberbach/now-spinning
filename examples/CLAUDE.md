# Examples

Each directory but `screens/` is a real album session. The tests replay its
`data.jsonl` and compare the result with `expected.json`, so an example asserts
that what it records is correct. Add one with the `export-example` skill.

## Track starts

A journal records what the pipeline concluded, which can differ from what was
playing. So each `truth.track_start` line has a `source` recording how its start
was found:

| `source`       | How the start was found                                       | What to check     |
| -------------- | ------------------------------------------------------------- | ----------------- |
| `fingerprint`  | The identifier named the track and measured its start         | Nothing           |
| `unlisted`     | The identifier measured it, under a title the tracklist lacks | Which track it is |
| `boundary`     | Music rose out of the gap before it                           | Which track it is |
| `extrapolated` | Guessed from the tracklist's durations                        | Track and time    |
| `manual`       | Someone listened and corrected it                             | Nothing           |
| `legacy`       | From before sources were recorded. Treated as reviewed        | Nothing           |

- To correct a start, edit its `t` and set its `source` to `manual`. For a track
  the export reports as `NOT PLACED`, write the line by hand. Then export again,
  because `expected.json` is derived from the starts
- Exporting again keeps `manual` and `legacy` starts unless a fingerprint
  measured the track
- Keep an existing example's `collection.release` line when exporting it again.
  It can hold MusicBrainz data that the original journal lacks

## Replays

A replay uses the identifier's recorded answers. Where the session recorded none
for a track, the replay builds a confident one from the tracklist.

## E-ink goldens

`<example>/eink/` holds every screen the panel would show during the session.
`screens/` holds the ones no session produces, from `_SCREENS` and
`_idle_screens` in `tests/notify/eink/test_eink_screens.py`.
