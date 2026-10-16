# The turntable

Now Spinning follows what the turntable is doing as a small set of states: the
needle is up, it has just landed, a record is playing, a gap or the run-out is
passing. Each change of state is a transition, and a named rule concludes each
transition, which the journal records. The rules read the verdicts and the noise
floor defined in [the audio signal](audio-signal.md).
[The playhead](playhead.md) reads each transition to work out which track is
playing, and a transition into `playing` may ask
[the identifier](identification.md).

## The states

| State         | Meaning                                                                                           |
| ------------- | ------------------------------------------------------------------------------------------------- |
| `idle`        | No record is playing. The needle is up or the platter is still                                    |
| `needle_down` | Sound has begun that is not yet music: a lead-in groove, the thump of a landing                   |
| `playing`     | Music has held long enough to be a track                                                          |
| `silence`     | Quiet sustained mid-side: a gap between tracks, or a rest in the music                            |
| `run_out`     | The side has ended and the needle is circling the run-out groove                                  |
| `stopped`     | True silence: the needle has been lifted or the platter stopped, mid-side or after the side's end |

A playback is one stretch from a needle drop to `idle`.

Every duration in the rules is a setting in `[turntable]`. A `min_` is the least
it takes to conclude something, and a `max_` is the most that changes nothing.

## Sustained music

Several transitions wait for sustained music rather than a single loud block, so
a needle-drop thump or a lone crackle never reads as playback.

- **Sustained**: music blocks have held for `min_playing_music_s` (1.5 s).
- **Part of the same music**: a dip without music shorter than `max_music_dip_s`
  (2 s), so a drum break or a quiet bar does not restart the wait.
- **Restarts the wait**: a quiet block, or no music for `max_music_dip_s`.

A transition into `playing` is stamped with the onset, the moment the music that
proved it began. The onset is earlier than the transition by the wait, and it is
the moment the playhead treats as the track's start. Out of a gap, a track often
opens below the music bound: a faint intro that rises into the music. Where an
unbroken run of audible blocks, dips into groove noise shorter than
`max_music_dip_s` allowed, began after the gap went quiet and ran into the
music, the onset is where that run began, at most 20 s before the music. A quiet
block ends the run, so the tail of the track before never joins it.

A transition out of a gap also records whether the quiet reached the noise
floor, within 2.5 dB of it, for a second. There the needle was lifted, not
resting in a groove. The bound is tighter than the surface-noise margin, because
a floor adopted in a run-out sits near groove noise.

## The side expectation

The turntable cannot tell a run-out from a gap on its own: both are quiet over
groove noise. The playhead holds the tracklist, and before each block it passes
the turntable the side expectation, which the playhead's document defines.

- **At the side's end**: the gap rules are off and the side-ending rules on, in
  `playing` and in `silence`.
- **Near a track's end**: one gap rule is armed.

Without an identified track the playhead passes neither, so a side ends only
through `silence`: its true-silence rule, which needs the quiet at the floor
rather than over groove noise, or its long-silence rule. A needle left in the
run-out of an unidentified side stays in `silence` for `max_silence_s` (60 s)
before it reads as the run-out.

## Leaving `idle`

Sound of any kind, music or not, that holds above the quiet bound for
`min_needle_down_signal_s` (0.5 s) is a needle drop (`sustained_signal`), and
the turntable moves to `needle_down`. A quiet block resets the wait.

## Leaving `needle_down`

| Rule                | Condition                                                           |
| ------------------- | ------------------------------------------------------------------- |
| `sustained_music`   | Sustained music: the turntable moves to `playing`                   |
| `quiet_after_onset` | Quiet for `min_idle_silence_s` (8 s): a false alarm, back to `idle` |
| `no_music_in_time`  | Sound for `max_needle_down_s` (30 s) without music: back to `idle`  |

```mermaid
stateDiagram-v2
    idle --> needle_down: sustained_signal
    needle_down --> playing: sustained_music
    needle_down --> idle: quiet_after_onset
    needle_down --> idle: no_music_in_time
```

## Gaps while `playing`

A gap is the silence between two tracks mid-side. While `playing`, any of the
rules below moves the turntable to `silence`. The rules differ in what kind of
quiet they catch.

| Rule                     | Condition                                                                                                             | Catches                                                               |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| `sustained_quiet`        | Quiet blocks for `min_gap_silence_s` (0.5 s)                                                                          | Clean gaps on a quiet pressing                                        |
| `no_music_in_deadband`   | No music block for `max_gap_silence_s` (4 s), and at most 20% of the blocks in that time audible                      | Gaps whose groove noise never reaches the quiet bound                 |
| `near_track_end_density` | Near a track's end and not at the side's end: over the last 2.5 s, at most 8% of blocks music and at most 20% audible | Short or noisy gaps between tight tracks, too loud for the rule above |

The share of audible blocks guards against a soft passage, which keeps at least
a quarter of its blocks audible, while a gap or run-out groove, clicks included,
stays at or under 15%.

The third rule's 2.5 s window is shorter than the others because a window as
wide as `max_gap_silence_s` still holds the music from before the gap and would
veto every gap the rule is for.

```mermaid
stateDiagram-v2
    playing --> silence: sustained_quiet
    playing --> silence: no_music_in_deadband
    playing --> silence: near_track_end_density
    silence --> playing: music_resumed
```

## Ending the side while `playing`

When the playhead reports that the side is at its end, a stretch without music
is the side ending rather than a gap, and the gap rules are off. What follows
depends on the quiet blocks. A needle circling the run-out groove keeps surface
noise above the floor. A lifted needle or a stopped platter reads as true
silence, at the floor.

| Rule                            | Condition                                                                                                                                                   |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `run_out_after_last_track`      | At the side's end, no music for `min_run_out_silence_s` (6 s), the current block above the floor, and at most 20% audible over the last `max_gap_silence_s` |
| `true_silence_after_last_track` | At the side's end, no music for `min_idle_silence_s` (8 s), the last 1 s at the floor, and the same audible guard                                           |

The audible guard matters here too, because a long decrescendo stays between the
quiet bound and the music bound for its whole length, and without the guard one
dip below the floor would end the side while the orchestra is still playing.

If the playhead is wrong and the side goes on, sustained music returns the
run-out to `playing`.

```mermaid
stateDiagram-v2
    playing --> run_out: run_out_after_last_track
    playing --> stopped: true_silence_after_last_track
    silence --> run_out: run_out_after_gap
    silence --> stopped: true_silence_after_gap
```

## Leaving `silence`

Sustained music resumes playback (`music_resumed`): the next track has begun, or
a quiet passage is over. The playhead reads that resume to determine whether the
track changed. Loud blocks short of sustained music count toward no other rule.

Nothing else is judged until the silence has lasted `max_gap_silence_s` (4 s),
because silence shorter than that is a gap. After that:

| Rule                         | Condition                                                                                                                |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `run_out_after_gap`          | At the side's end, silence for `min_run_out_silence_s` (6 s), and at least half the blocks of the last 6 s off the floor |
| `true_silence_after_gap`     | A whole `min_idle_silence_s` (8 s) window of blocks with fewer than half off the floor, and the last 1 s at the floor    |
| `run_out_after_long_silence` | Silence for `max_silence_s` (60 s), and the last whole window at least half off the floor                                |

A block is off the floor when it is surface noise or above the quiet bound. The
first rule is judged over the stretch it waits for, so a click after a needle
lifted earlier in the silence is no run-out. The second rule is judged a whole
window at a time, so a needle lifted after a stretch off the floor is still seen
at the next window. "At the floor" for the last second allows one click in it,
and a window that closes without it stays open, so a faint intro arriving as the
window closes is never a lift, and a click as it closes delays the lift by a
block. A window still open at twice its length is judged on its fraction alone,
because an intro fills half of it by then.

The third rule is for a run-out the playhead did not expect: nothing identified
the side, or its last track is published longer than it plays. Because the floor
adopts nothing in `silence`, without the rule the state would last until the
needle lifts. Surface noise for a minute is longer than any gap, so it is judged
the run-out wherever the playhead believes it is.

## Leaving `run_out`

| Rule            | Condition                                                                                                             |
| --------------- | --------------------------------------------------------------------------------------------------------------------- |
| `run_out_ended` | The noise dies down: a `min_idle_silence_s` (8 s) window with at most 20% of its blocks off the floor, back to `idle` |
| `music_resumed` | Sustained music, unexpected in the run-out: back to `playing` for the playhead to re-evaluate                         |

The floor adopts the run-out's groove noise, so a run-out nobody lifts the
needle from ends on its own as the floor rises to meet that noise.

## Leaving `stopped`

`stopped` is the needle up or the platter still, whether the side had ended or
was lifted mid-track.

| Rule               | Condition                                                              |
| ------------------ | ---------------------------------------------------------------------- |
| `quiet_after_stop` | Quiet for `min_idle_silence_s` (8 s) confirms it: back to `idle`       |
| `sustained_signal` | Sound for `min_needle_down_signal_s` (0.5 s) is the next side going on |

```mermaid
stateDiagram-v2
    run_out --> idle: run_out_ended
    run_out --> playing: music_resumed
    stopped --> idle: quiet_after_stop
    stopped --> needle_down: sustained_signal
```

## Giving up on sound that never ends

`needle_down` and `playing` are entered on a level and left when that level
changes, so an unchanging input would hold them for as long as it lasts. Each
has a bound back to `idle`.

| State         | Bound                      | What it catches                                                                                                                                                                                                                                       | What gets out of `idle` afterwards                             |
| ------------- | -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| `needle_down` | `max_needle_down_s` (30 s) | Sound that never becomes music: [hum](https://en.wikipedia.org/wiki/Mains_hum), a [ground loop](<https://en.wikipedia.org/wiki/Ground_loop_(electricity)>), a turntable left running                                                                  | Sustained music, so a record put on over the hum still plays   |
| `playing`     | `max_playing_s` (45 min)   | Music with no gap: a [locked groove](https://en.wikipedia.org/wiki/Unusual_types_of_gramophone_records#Sound_recorded_in_locked_grooves), or a [line input](https://en.wikipedia.org/wiki/Line_level) connected to something other than the turntable | Nothing. More music is the same input, so only quiet clears it |

`idle` keeps what it gave up on until the input goes quiet, so the same noise
raises one transition rather than one every time the bound is reached. Entering
`idle` any other way drops the rejection, so a record played over the hum leaves
the next lead-in on the sound rule.

`max_playing_s` clears the longest side of any record by a wide margin, because
giving up early means dropping a record that is playing. It is the only rule
(`played_too_long`) that takes `playing` to `idle`.

## No signal

A block with no signal (see [the audio signal](audio-signal.md#classification))
is no evidence of what the turntable is doing. The rules run on a clock that
stops while there is no signal, so a stretch of it neither ends a state nor
counts toward one. No signal mid-track leaves the track playing, and no signal
in a gap doesn't read as the needle lifting. The music onset a transition into
`playing` records is still on the time base.

No signal stops the clock for 5 s at most. Past that, the zeros count as quiet
like any other block, because a source that goes on delivering them has gone
quiet.

## Appendix: in the code

- `now_spinning/analyze/turntable.py`: the states, the rules, the sustained
  music wait, the density windows, and the side expectation type
- `now_spinning/analyze/playhead.py`: where the side expectation is decided
- `now_spinning/config.py`: `TurntableConfig` and its validators
- Journal entries: `turntable.transitioned`, with `from_state`, `to_state`,
  `rule`, the level and the floor at that block; `turntable.window_closed`, with
  the fraction of a window off the floor and the block it closed on
- Tests: `tests/analyze/test_turntable.py`
