# The audio signal

Now Spinning measures the turntable's audio in small blocks. It classifies each
block as quiet, audible, or music, and a quiet block as surface noise or at the
floor. Every decision about what [the turntable](turntable.md) is doing starts
from those classifications. The [identifier](identification.md) receives clips
of the same audio.

## Blocks

The audio source (e.g. the turntable's
[USB audio interface](https://en.wikipedia.org/wiki/Audio_interface)) delivers
audio in fixed blocks of `[audio] block_ms`, 100 ms by default.

## Levels and frequency

A block's level is measured in [dBFS](https://en.wikipedia.org/wiki/DBFS):
[decibels](https://en.wikipedia.org/wiki/Decibel) relative to full scale, so a
level is negative and closer to zero is louder. Full scale is the loudest a
16-bit sample can be. A block of digital zeros reads as −120 dBFS.

The level is measured over the 300 Hz to 5 kHz
[band](https://en.wikipedia.org/wiki/Spectral_band) only, because noise is
loudest outside it.

| Band           | What is in it                                                                                              |
| -------------- | ---------------------------------------------------------------------------------------------------------- |
| Below 300 Hz   | Turntable [rumble](<https://en.wikipedia.org/wiki/Rumble_(noise)>), often the loudest thing on the platter |
| 300 Hz – 5 kHz | The music                                                                                                  |
| Above 5 kHz    | The hiss and clicks of a silent groove                                                                     |

Within the band, a gap or run-out groove measures far below the quietest
playing, which stays above −60 dBFS on every record measured.

Every level in `[turntable]` is therefore a figure over that band, 20 to 30 dB
below what a broadband meter would show for the same sound. Compare a setting
only with the levels the journal records, never with a meter in another program.

## Classification

Bounds in `[turntable]`, `max_quiet_dbfs`, `max_groove_noise_dbfs`, and
`min_music_dbfs`, divide the level scale into ranges. Each block falls in one of
them:

```
−120 dBFS             −80               −66               −44             0
|  quiet              |  groove noise   |  faint music    |  music        |
                      |<----------- deadband ------------>|
```

| Range                  | Level (dBFS) | What is in it                                                |
| ---------------------- | ------------ | ------------------------------------------------------------ |
| Quiet                  | −80 or less  | A clean gap, or the needle lifted                            |
| Deadband: groove noise | −80 to −66   | A lead-in, a noisy gap, or a soft passage between loud notes |
| Deadband: faint music  | −66 to −44   | A soft passage, a fade, or a click in a gap                  |
| Music                  | −44 or more  | A record playing                                             |

The turntable reads verdicts from a block's range. Each verdict is a yes or no
about the block:

| Range        | Quiet | Audible | Music |
| ------------ | ----- | ------- | ----- |
| Quiet        | ✓     |         |       |
| Groove noise |       |         |       |
| Faint music  |       | ✓       |       |
| Music        |       | ✓       | ✓     |

The quiet and music ranges are where one block is evidence. A quiet block counts
toward a gap or the needle lifted, and a music block toward a record playing.

A single block in the [deadband](https://en.wikipedia.org/wiki/Deadband) is
ambiguous because the quietest music and the loudest groove noise overlap there.
It shows the needle is down, but not whether the record is in a soft passage or
a gap. The turntable separates the two by counting audible blocks over a window.
If enough are audible, it's a soft passage. If few are and no music has played,
it's a gap. Because music blocks count as audible, a stretch of music never
reads as a gap.

A block of digital zeros has no signal. The source measured nothing, which
happens before the device delivers its first block or when it fails for a
moment. The block is still in the quiet range, and
[the turntable](turntable.md#no-signal) decides what to make of it.

## The noise floor

A quiet block is one of these:

| Quiet block   | What is in it                                                      |
| ------------- | ------------------------------------------------------------------ |
| Surface noise | The needle in a spinning groove: a gap between tracks, the run-out |
| At the floor  | The needle lifted, or the platter still                            |

The difference is a few dB of groove noise. That level depends on the turntable,
the interface and the pressing, so no fixed bound separates the two. The
[noise floor](https://en.wikipedia.org/wiki/Noise_floor) is instead adopted from
the audio: the level of quiet when nothing is left to play. A quiet block more
than `[turntable] noise_floor_margin_db` above the floor is surface noise.

The floor adopts only from quiet blocks when nothing is left to play: the needle
lifted, the platter still, or the needle circling the run-out after a side ends.
A gap's groove noise never moves the floor, because music follows it. A needle
left in the run-out does, and once the floor has risen to that noise, the
run-out reads as at the floor, the same as a lifted needle.

A needle lowered onto a record lands with a sound, then plays the lead-in
groove's noise, which can be as quiet by level as a lifted needle's. So in
`idle` and `stopped`, the floor only falls until `[turntable] max_needle_down_s`
has passed since the last block louder than quiet, whatever state that block
came in: the side's music counts as much as a needle landing. Without this, a
lead-in groove becomes the floor, and every gap on the side reads as a lifted
needle. A quieter block still lowers the floor, because it proves the floor is
at most that loud, and with no floor adopted the first quiet block becomes the
floor. The run-out adopts from every quiet block regardless, because its groove
noise must become the floor for it to end.

The floor falls fast toward a quieter block and rises slowly toward a louder
one, so it follows the quietest level while still rising when the setup gets
noisier, such as a turntable switched on after the process started. The first
quiet block above digital zero becomes the floor, and a block of digital zeros
never moves it. Until then, every quiet block reads as at the floor.

## The clip

A clip is the audio sent to the identifier to name what is playing. It is the
most recent stretch of audio at request time, so what the identifier names is
what played during those seconds.

The source keeps the last `[audio] max_clip_s` seconds of audio (20 by default)
in a ring. An attempt goes out once `[audio] min_clip_s` seconds (12 by default)
of music have played, and sends all the music since it began, up to the whole
ring, so a clip never reaches back into a needle drop or a gap.

A clip is mixed down to [mono](https://en.wikipedia.org/wiki/Monaural_sound) and
[resampled](https://en.wikipedia.org/wiki/Sample-rate_conversion) to 8 kHz, the
format the identifier's fingerprinting uses. Keeping the source's rate and
channels adds nothing a fingerprint uses and makes the upload about 11 times
larger.

The journal records the clip's level as sent. Resampling removes everything
above about 3.4 kHz and keeps everything below 300 Hz, so that level compares
with neither the level trace nor a broadband meter.

## The level trace

The level trace is the journal's record of every block's level, written while
`[journal] levels` is on. A replay runs the process again from it without the
audio. Once quiet has outlasted every rule still judging it, the trace keeps one
level per `[journal] idle_level_period_s` (1 s), so an idle turntable doesn't
fill the journal. Because that level is the loudest block in the period, a click
or a needle drop still shows.

## When audio stops

An audio device that stops delivering blocks is restarted rather than read as
silence: after 5 s with no block the process exits, and the systemd unit
restarts it. The journal counts the blocks the device drops.

## Appendix: in the code

- `now_spinning/audio/`: `pcm.py` (the samples' type), `source.py` (the source
  and the ring), `device.py` (the USB interface, stall and dropped-block
  detection), `wav.py` (replay and the recording's file), `recorder.py` (a
  recording, started and stopped on request), `levels.py` (the in-band
  measurement and the floor), `clips.py` (the clip)
- `now_spinning/analyze/audio_signal.py`: classification and the level trace
- `now_spinning/config.py`: `AudioConfig`, `TurntableConfig` and their
  validators
- Journal entries: `levels`, `audio.dropped_blocks`, `audio.stalled`,
  `source.exhausted`, and `floor.adoption`, with what the floor may adopt
  (`none`, `quieter` or `any`) at each change
- Tests: `tests/audio/`, `tests/analyze/test_audio_signal.py`
