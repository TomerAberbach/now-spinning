# How playback detection works

Three layers cooperate, each composed over the one below.
**`analyze/audio_signal.py`** measures the signal and classifies each block
against the level bounds and the noise floor. **`analyze/turntable.py`** reads
those blocks as the playback states below. **`analyze/album_session.py`**
determines what each transition means: which events to send, when to call the
identifier (through `analyze/identify_scheduler.py`), whether an answer stands
(`analyze/acceptance.py`), and where the playhead is (`analyze/playhead.py`).

A layer reads only its neighbour's public API. Only a `SideExpectation` is
passed downward, whether the needle is near a track's end or a side's, because
telling a run-out from an inter-track gap takes the tracklist, which only the
top layer has. No layer reads a clock: timing arrives as a monotonic `now`, and
the wall-clock instant a sink reports is stamped in
`analyze/playback_reporter.py`, where sink vocabulary begins.

> Maintenance: this document mirrors the code. When changing block
> classification in `audio_signal.py`, transition rules in `turntable.py`,
> resume/identify behavior in `album_session.py`/`playhead.py`/
> `identify_scheduler.py`, match acceptance in `acceptance.py`, or the related
> config keys, update the diagrams and tables here in the same change.

## Block classification

Every 100 ms block is classified. Its level is the RMS over the music band only
(300 Hz – 5 kHz, `audio/levels.py`), not broadband: turntable rumble and record
warp sit below that band and are often the loudest thing on the platter, so a
broadband meter barely moves between a pianissimo passage and a silent groove.
In-band, every measured record's gaps and run-out settle onto a groove floor
near −83 dBFS while even the quietest playing stays above −60. So every level
bound below sits 20–30 dB lower than its broadband equivalent would be.

Blocks are classified against those bounds and the adaptive noise floor (learned
only while `idle`/`stopped`/`run_out`):

| Class         | Meaning                                                                                               |
| ------------- | ----------------------------------------------------------------------------------------------------- |
| music         | level ≥ `min_music_dbfs` (−44)                                                                        |
| musicish      | level ≥ `max_groove_noise_dbfs` (−66): music, or deadband too loud to be groove noise (quiet playing) |
| quiet         | level ≤ `max_quiet_dbfs` (−80)                                                                        |
| deadband      | between quiet and music: lead-in groove, loud crackle, quiet passages, gap groove noise               |
| surface noise | quiet but > noise floor + `noise_floor_margin_db`: stylus in a groove                                 |
| true silence  | quiet at the floor: needle lifted / turntable off                                                     |

Until a floor has been learned (a process that goes straight to playing, or an
input that starts digitally dead), no quiet block reads as surface noise, so
long quiet resolves toward `stopped`/`idle`, where the floor gets learned.
Learning during `run_out` serves the same recovery: a lifted needle's residual
noise must become the floor, or the run-out never settles. The same learning
ends a run-out nobody lifts the needle from: the floor slowly inflates toward
the groove noise until the run-out reads as silence and settles to `idle` on its
own.

Density, not any single block, tells quiet playing from gap/run-out groove
noise: quiet passages keep ≥ ~25% of blocks above the groove bound, while real
gaps and run-outs (clicks and swish included) stay ≤ ~15%. The rolling musicish
fraction over the trailing `max_gap_silence_s` gates the deadband-gap rule and
the run-out rule below. The near-end rule is gated the same way over its own 2.5
s window: the wider window still contains the music that preceded the collapse,
and would veto every gap the rule exists to catch.

## Playback states

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> needle_down: signal ≥ min_needle_down_signal_s
    idle --> needle_down: sustained music (1), once signal alone is rejected (3)
    needle_down --> playing: sustained music (1)
    needle_down --> idle: quiet ≥ min_idle_silence_s (false alarm)
    needle_down --> idle: no music within max_needle_down_s (3)
    playing --> idle: no gap within max_playing_s (3)
    playing --> silence: gap detected (2)
    playing --> run_out: end of side + no music ≥ min_run_out_silence_s + surface noise
    playing --> stopped: end of side + true silence ≥ min_idle_silence_s + musicish ≤ 20%
    silence --> playing: sustained music (1) — next track or quiet passage over
    silence --> run_out: end of side + quiet ≥ min_run_out_silence_s + noisy ≥ 50%
    silence --> stopped: min_idle_silence_s window < 50% noisy
    run_out --> playing: sustained music (unexpected — re-evaluate)
    run_out --> idle: min_idle_silence_s window ≤ 20% noisy
    stopped --> needle_down: signal ≥ min_needle_down_signal_s
    stopped --> idle: quiet ≥ min_idle_silence_s
```

**(1) Sustained music**: music blocks persisting `min_playing_music_s`, where
dips shorter than `max_music_dropout_s` don't restart the clock. A needle-drop
thump or a lone crackle never reads as playback. The music that gets a rejected
signal out of `idle` is the same clock `needle_down` finishes, so the debounce
is paid once.

**(2) Gap detection** while `playing`, three rules:

| Rule             | Condition                                                                                                                                                  | Catches                                                                              |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| strict quiet     | quiet blocks sustained `min_gap_silence_s`                                                                                                                 | clean gaps on quiet pressings                                                        |
| deadband gap     | no music block for `max_gap_silence_s` **and** trailing musicish fraction ≤ 20%                                                                            | gaps whose groove noise never reaches true quiet, without misreading quiet passages  |
| near-end density | armed at ≥ 80% of the track's expected duration (not on the side's last track): trailing 2.5 s window with ≤ 8% music blocks **and** ≤ 20% musicish blocks | short/noisy gaps between tight tracks, including ones too loud for the deadband rule |

Both end-of-side rules use the same musicish-fraction gate, so a last track's
quiet ending reads as neither the run-out nor a stop. A long decrescendo sits in
the deadband for its whole length, which the quiet timer counts as though it
were groove noise, so without the gate one dip below the floor ends the side
while the orchestra is still playing.

**(3) Giving up on an input that never ends**: the states below are entered on a
level and left only when that level changes, so an unchanging input holds them
for as long as it lasts. Each has a `max_` back to `idle`. Because `idle`
records what it gave up on until the input goes quiet, the same noise raises one
transition rather than one every time the bound is reached. Entering `idle` any
other way forgets it, so a record played over the hum leaves the next lead-in on
the signal rule.

| State         | Longest it may last        | What it catches                                                                                                 | What gets out of `idle` afterwards                                                                |
| ------------- | -------------------------- | --------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| `needle_down` | `max_needle_down_s` (30 s) | signal that never becomes music: hum, a ground loop, a turntable left running                                   | sustained music: a record put on over the hum still plays, `min_playing_music_s` later than usual |
| `playing`     | `max_playing_s` (45 min)   | music with no gap at all: a locked groove, or a line input left connected to something that isn't the turntable | nothing. More music is the same input, so only quiet clears it                                    |

`needle_down`'s bound is generous next to any lead-in groove. `playing`'s clears
the longest LP side by a wide margin, since giving up early means dropping a
record that is playing. Nothing else produces `playing → idle`, so the
`turntable.transitioned` entry identifies it without a reason field.

"End of side", "end of record" and "near track end" come from the playhead.
**End of side** means the playhead is in the tail (≥ 80%) of the side's last
track, or anywhere in that track when its duration is unknown; **near track
end** is the same 80% signal for any track. **End of record** is an end of side
on the record's last side, which is the highest side letter its tracklist uses,
so a side A that will be flipped is told from a side B that finishes the record.
Which of run-out and stopped applies depends on the quiet: a stylus looping the
run-out keeps surface noise above the floor, while a lifted needle reads as true
silence.

## What transitions mean (album session + playhead)

A `playing → silence` is held, not sent: quiet passages inside a track look
identical to gaps. The resume decides what it was.

Two kinds of resume can't be judged locally, so they hold the resume too and let
an identification arbitrate. Before the first identification, no playhead
exists, and an identifier play offset reaching back past the gap's onset proves
the track was already playing. Past the expected end of an identifier-seeded
duration the number itself is suspect, since the identifier may have matched a
different edit of the recording. There the fingerprint decides: the collection
search prefers the next track, and a confirmed track change also counts as that
track's one verify. A verify stands only against a published duration: against
an identifier-seeded one every resume inside the band asks, since the band
itself may be the other edit's. A duration lent by a pressing filed on
MusicBrainz is trusted the same way as a seeded one, for the same reason, and
the seeded one displaces it on the track the identifier fingerprinted.

Events the arbitration confirms go out back-dated to when they happened, and
when identification gives up they are sent rather than dropped. A fresh quiet
spell while holding folds into the original held gap, but the arbitrating
identification keeps its schedule (except for the bounded resume deferral), so a
very quiet next track can't delay the arbitration indefinitely. An
identification a held gap interrupted resumes with its attempt count intact,
whether the resume proves the gap spurious or asks the identifier to verify or
arbitrate. Where it has no attempts left, the identification gives up there, and
the journal hold settles as unidentified. Held events don't wait out all of
`max_attempts`: after three failed attempts they go out anyway, and a later
match corrects the track with a playing update.

Whether a track ending also ends the side is the same **end of side** signal,
read as the track ends. So a gap that turns out to be the side's last says so
where it happens, rather than waiting for the run-out behind it to correct it,
and a needle lifted mid-side ends a track and nothing more. A `run_out` is the
exception that answers for itself: the needle reaches one only by playing off
the last track. A record nothing identified has no playhead, so neither its
run-out nor its side end is ever detected.

Whether playback ending also ends the record is the **end of record** signal,
read before the playhead is reset rather than after, since the reset is what
forgets which record it was. So `playback_ended` says which endings are a flip
and which are a record finished, and a sink suggesting what to put on next has
what it needs to tell them apart.

A re-drop from `stopped` is a playback boundary like `idle`, though the
turntable never passed through it: what goes on next may be another record. So
`stopped → needle_down` resets the playhead, moves the session's generation, and
holds the journal for what plays next, as a needle leaving `idle` does.

A `→ run_out` is likewise held ~12 s before announcing: a last track's quiet
fade can blip into run-out and right back (real blips revert within ~6 s), while
a genuine run-out persists until the needle lifts. Music returning inside the
window drops both events. The playhead stands and nothing is re-identified:

```mermaid
flowchart TD
    G["playing → silence (held)"] --> R{"music resumes:<br/>fraction of expected duration played"}
    R -->|"no playhead yet"| HOLD["keep holding both events,<br/>ask the identifier to arbitrate"]
    R -->|"≥ 95% of an identifier-seeded duration"| HOLD
    HOLD -->|"same track was already playing"| DROP["quiet passage: drop both events"]
    HOLD -->|"different track / started after the gap"| REAL["emit silence + playing<br/>with the fresh playhead"]
    HOLD -->|"identification gives up"| REAL
    R -->|"past the side's last track"| REID["gap real, playhead stays<br/>emit silence + playing, ask the identifier"]
    R -->|"&lt; 50%"| SAME["gap spurious<br/>drop both events"]
    R -->|"50–95% (ambiguous)"| V["gap spurious, ask the identifier<br/>drop events, once per track against a Discogs duration"]
    R -->|"≥ 95% of a Discogs duration"| ADV["gap real, advanced<br/>emit silence + playing, no identify"]
    V -->|"identifier says different track"| UPD["emit playing update"]
    V -->|"identifier confirms same"| NONE["no events; further ambiguity free<br/>against a Discogs duration"]
    ADV -->|"next track has no duration"| SEED["one identify to seed the identifier's duration"]
    ADV --> ANCHOR["next track anchored where<br/>the music came back, before the debounce"]
    ESC["silence escalates to<br/>run_out / stopped / idle"] --> FLUSH["held gap is real:<br/>emit it first"]
```

Identification itself ("identify once per track, then track locally"):

- **Identification is submit/apply, not a call.** One step builds the clip,
  journals `identify.request` and starts a task. The loop keeps measuring audio
  while the task is out, and a later step weighs whatever came back. It used to
  be a blocking POST, and a stall as long as an inter-track gap made that gap
  vanish outright: the quiet never reached the turntable, so there was no
  silence, no resume, no boundary and no webhook. Everything downstream of the
  answer still happens on the loop: the confidence gates, the seed, the events,
  and the journal-file placement.

  ```mermaid
  flowchart TD
      DUE["identification due<br/>(and none already out)"] --> CLIP["build the clip<br/>journal identify.request"]
      CLIP --> TASK["task: POST to the identifier,<br/>then match the collection"]
      CLIP --> LOOP["the loop keeps measuring<br/>levels, gaps, transitions"]
      TASK --> BACK{"back, on a later step"}
      BACK -->|"generation moved"| STALE["drop; journal work.stale<br/>charge the attempt"]
      BACK -->|"deadline passed"| TO["journal work.timed_out<br/>count the attempt, retry"]
      BACK -->|"answer"| GATE["confidence gates → accept → seed → events"]
      LOOP -->|"a gap is held"| CANCEL["cancel it; journal work.stale<br/>charge the attempt; the resume re-schedules"]
  ```

- The seed subtracts the identifier's play offset from where in the clip the
  match ended (`sample_end_time_offset_ms`), never from when the answer arrived
  and never from the clip's own end. The identifier matches a region of the clip
  and measures the offset against the end of that region, so anchoring to the
  reply would push every track start later by the round trip, and anchoring to
  the clip's end by whatever went unmatched. That is 0.3 to 3 s on a first
  attempt and over 5 s on a full-ring retry, and it drags the playhead,
  `at_end_of_side`, the overrun check and every observed duration with it.

- A gap held while an identification is out cancels it: the clip is from before
  the gap, and an answer about the previous track cannot be seeded into a side
  that has moved on. The resume path re-schedules on the attempts left under
  `max_attempts`: the cancelled call counts as one, because it was made either
  way, and a track flapping in and out of quiet would otherwise re-schedule
  forever without ever reaching the cap.

- Identification is deferred `clip_s` after `playing` so the clip is music, not
  the needle drop. It gets up to `max_attempts` tries, each retry waiting half a
  `clip_s` longer than the last (18, 24, 30, 36 and 42 s at the default 12 s
  clip, capped at 45 s), with full-ring clips on retries. The attempts span a
  whole track rather than its first minute: an intro that fails to fingerprint
  must not cost the track, and later attempts sample past it.

- Audio bound for the identifier is filtered before it is downsampled to 8 kHz.
  Interpolation alone barely attenuates anything above the new Nyquist, so
  vinyl's broadband high end would alias back onto the music at full strength,
  enough to lose a quiet intro or to fingerprint as some other record entirely.

- A resume pushes a due identification back a full `clip_s` (at most three
  times) so the clip contains music rather than the quiet stretch that
  interrupted it. Sampling at the resume captures mostly gap and the audio
  before it, so the clip reads as the previous track and arbitrates a real
  boundary away.

- A match's confidence must reach `min_confidence`, or
  `min_confidence_in_collection` when it fuzzy-matches a release in the Discogs
  collection (owning the record is a strong prior). Featured-artist credit lists
  match the primary credit. A title is searched by each of its forms, and the
  form scoring highest answers, the earlier of two that tie: as given, then
  without its trailing qualifier ("Song (Intro)", "Song - Live" match "Song"),
  then a qualifier of three words or more as a title of its own ("Main Theme -
  Nausicaä Of The Valley Of The Wind" matches the track named for the work). The
  order matters where forms tie at an exact match, and the score where they do
  not: "Overture - The Phantom Of The Opera" as given fuzzy-matches the title
  track, and its base names the overture exactly. A match on a derived form must
  clear the full `min_confidence`, since each admits more than the title did.
  Readings that tie on title are resolved by artist agreement, then
  identifier-vs-Discogs duration closeness where every reading publishes one and
  the closest agrees within 20 s, then agreement with the playhead, then the
  earliest position across the whole collection. A duration ranks only what was
  measured, so a track Discogs left blank never loses a tie to one it filled in;
  and a side is played from its top, so the earlier track wins.

- A match below `min_confidence` must also have its credit agree with the
  release's, at a bar that drops where the playhead corroborates the reading.
  The bar is set aside for a cover: where the title matched exactly and whole
  names the credited artist's work and nobody else's, which is learned from
  MusicBrainz per title when `[musicbrainz]` is on, a disagreeing credit is a
  performer of their piece, and such a match takes the in-collection confidence
  bar whichever form of the title found it. A title MusicBrainz files more works
  under than a page holds is a common one and never qualifies.

- The fuzzy match is on the title alone against `min_match_ratio`; the artist
  only ranks the titles that clear it. A record's two credits disagree
  constantly: Discogs credits a soundtrack to its composer and the identifier
  credits each cue to the singers on it, so an average of the two both admitted
  a title naming no track on the tracklist and rejected an exact title whose
  performers the release does not name.

- Where two records in the collection both contain the identified recording,
  both readings are kept and the likeliest is what the sinks are told. Each
  identification narrows them: a reading that cannot explain the new track is
  dropped. While more than one remains, a resume asks for an identification
  rather than advancing along a tracklist, since which tracklist to read is the
  question; after three such boundaries the likeliest is taken as right. An
  identification naming the same records again narrows nothing, so the
  boundaries already spent still count. The journal is named only once one
  reading remains, because a name guessed from the likeliest is split over by
  the identification that settles on the other. Two tracks of *one* record are
  always one reading, because a title variant ties its base title by design.

- The identifier answers with every identification a clip fingerprints as, and
  each is matched against the collection. Its score measures the audio and
  records nothing about which records are in the collection, so a cue from a
  deluxe edition can outrank the pressing being played. An identification that
  matches a release wins over one that does not, and confidence separates
  identifications matching the same release, where it distinguishes two edits of
  a track and so where in it the needle is. The identification taken keeps its
  own play offset and duration.

- A match accepted on that lower in-collection bar must also fall where the
  needle could have reached: the tracked track or the one after it. The lower
  bar confirms the release, and a match below the full bar still picks the wrong
  track of the right release easily, worst of all on a record whose tracks share
  material. So weak acceptance is granted only onto where the needle could be: a
  match that jumps backwards or skips ahead is dropped and the local playhead
  stands. A match clearing the full `min_confidence` may fall anywhere (a lift
  and re-drop mid-side), as may any match once nothing is tracked, since the
  playhead resets at `idle` and at a re-drop from `stopped`.

- How well the credits must agree for a weak acceptance depends on whether the
  playhead constrains it. A playhead on the record the match names holds it to
  the track beside the needle, so a credit scoring 0.6 corroborates it. With no
  playhead, or one following a different record, the credit is the whole of the
  check and the bar is 0.8. One session gave up on a side's first track, which
  left the second one's answer, at the floor confidence of 25, admitted with
  nothing checking where it fell. The bar stops short of the 1.0 that whole-word
  containment scores: the wrong credits measured reach 0.42, the genuine
  variants 1.0 once "&" and accents are normalized, and a genuine credit in
  another word order 0.49.

- The seed adopts the identifier's track duration when Discogs lists none,
  unless the identification and the track are a medley and one of its parts,
  because the medley's length is not the track's. Without a duration the verify
  bands, near-end rule, and overrun check are disarmed. A seeded duration is
  kept beside the track rather than written into it, so the track stays as
  Discogs published it and a span measured against it lowers no plausibility
  floor. It arms the timing model but is never trusted to advance tracks locally
  or to hold a spent verify: the identifier may have matched a different edit of
  the recording. A match on a part of a medley after its first is trusted the
  same way whatever the tracklist publishes, and it anchors no span, because the
  play offset is measured from the recording the identifier named, which starts
  the length of the earlier parts away from the track. A slash inside
  parentheses separates qualifiers rather than parts.

- Confirmed boundaries also measure durations: fingerprint-anchored track start
  to where the track's music stopped, cached per release/position
  (`durations.json` in the cache directory). A span the playhead closes on any
  track but the following one is discarded, because whatever played in between
  went unidentified inside it and the span timed those tracks too. Cached
  medians fill duration-less tracklists on the next play as trusted durations
  (sides' last tracks are never measured, whatever closes the span: run-out
  anchors under-measure fades; a same-track re-seed that moves the start anchor
  \> 10 s distrusts the whole span). A local advance stops at the side's last
  track rather than following the tracklist onto the next side, so the run-out
  stays detectable and the last track stays unmeasured. `durations-report` lists
  observations missing from or contradicting Discogs.

- A playhead running `max_overrun_s` past the track's expected end with no gap
  seen means a missed segue: one re-identify per track.

- A confident match that no collection release fuzzy-matches is what a record
  bought since startup looks like. So the album session asks the collection for
  its newest additions (at most once per `min_additions_interval_s`) and holds
  the identification, against the generation the collection promised to move
  past. If the record turns up, the seed comes from that held identification
  rather than from another identifier call, while the side is still playing.
  Looking again is the same fuzzy match, so it goes out to a thread and arrives
  in a later step under the same staleness rules as an identify, and what comes
  back is judged and anchored exactly as the first answer would have been: the
  same confidence bars, the same reach from the playhead, and the track's start
  at the moment the clip was taken rather than the step the second look arrived
  on. A second look that finds nothing keeps the identification held for the
  collection's next move, and while that fetch is still promised a later
  unmatched answer takes the held one's place rather than being dropped for a
  request the collection would refuse inside its interval. The identification is
  dropped once the session's generation moves: another answer seeded the
  playhead, or playback returned to idle. An inter-track gap keeps it.

- "Nothing matched" and "the service is refusing the client" both arrive as a
  status code in a 200 response, and only the first is a normal part of playing
  records. An exhausted quota, a rate limit, or a rotated key is logged as a
  refusal and puts the client on a 10-minute cool-off, rather than spending all
  of every track's `max_attempts` on calls that cannot succeed. Codes about the
  audio (no result, no fingerprint) are answers, not refusals, and keep their
  retries. The answer reaches the album session as one of two kinds: an
  identified clip, with whatever the collection made of it, or an unidentified
  one with how the call ended (unrecognized, clip unusable, refused,
  unreachable). Only an identified answer is weighed against the confidence
  bars. An unrecognized clip is journaled as such, a refusal waits out the
  cool-off and costs no attempt, and the other two were journaled where they
  happened and cost their attempt.
