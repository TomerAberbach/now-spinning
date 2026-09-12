# Glossary

## Session lifecycle

| Term         | Definition                                                                                                                                            | Aliases to avoid           |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| **Record**   | The physical vinyl disc on the platter                                                                                                                | Disc, LP, album (for this) |
| **Side**     | One face of a disc, the unit a needle drop begins and a run-out groove ends                                                                           | —                          |
| **Playback** | One continuous stretch of the needle on the record, from a needle drop until the turntable returns to idle: roughly a side, ended by a flip or a lift | Play, spin                 |
| **Session**  | The playing of one record, its sides in whatever order, captured by one journal                                                                       | Listening session (vague)  |
| **Process**  | One invocation of the service, from start to exit, spanning any number of sessions                                                                    | Run, boot, launch          |

## Audio & signal

| Term               | Definition                                                                                                                  | Aliases to avoid            |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------- | --------------------------- |
| **Block**          | The fixed-size chunk of PCM the capture delivers: the unit of measurement, classification, and stepping                     | Frame, buffer, chunk        |
| **Time base**      | The audio's own clock, `t`: seconds of audio since the process began, one origin across every journal of a process          | Wall clock, timestamp       |
| **Level**          | An in-band (300 Hz – 5 kHz) RMS measurement in dBFS, never broadband                                                        | Volume, amplitude, loudness |
| **Noise floor**    | The adaptive estimate of the groove/room quiet level, learned only in states where no music can be playing                  | Baseline, silence level     |
| **Classification** | The verdicts on one block against the level bounds and the noise floor: music, musicish, quiet, and surface noise           | Frame classification        |
| **Music**          | The classification of a block loud enough to call music                                                                     | Signal (for this)           |
| **Musicish**       | The classification of a block louder than plausible groove noise: music or quiet playing, the verdict density rules run on  | Music-like                  |
| **Quiet**          | The classification of one block whose level is at or below the quiet bound; a property of a moment, never of a stretch      | Silence (for a block)       |
| **Surface noise**  | A quiet block with sound above the learned floor (crackle, groove sound), which means the needle is down                    | Above-floor, noise          |
| **True silence**   | Quiet with no surface noise: the needle lifted or the platter still, resolving toward stopped and idle                      | Dead air                    |
| **Density**        | The rolling fraction of blocks meeting a classification over a window; what separates a quiet passage from a gap            | Ratio, rate                 |
| **Level trace**    | The journaled sequence of levels, per-block while playing and coarse (loudest block per window) while idle                  | —                           |
| **Clip**           | The PCM excerpt taken from the ring buffer and sent out for identification; the only data forwarded between analysis layers | Sample, snippet             |
| **Dropped block**  | A block the capture lost to ring-buffer overflow, reported by the source                                                    | Overrun (for this), glitch  |

## Turntable

| Term               | Definition                                                                                                                                          | Aliases to avoid                              |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- |
| **State**          | What the turntable is doing right now: idle, needle_down, playing, silence, run_out_groove, stopped                                                 | Mode, phase                                   |
| **Transition**     | A change from one state to another, containing only the two states, with no timestamp of its own                                                    | State change                                  |
| **Idle**           | The resting state: nothing on the platter making sound, where the noise floor learns and the level trace goes coarse                                | Standby, off                                  |
| **Needle drop**    | The moment the stylus lands: the event that holds the journal, cancels in-flight work, and opens the needle-down window                             | Onset (for this), needle down (for the event) |
| **Needle down**    | The state between a needle drop and its resolution: signal sustained but not yet confirmed as music, ending in playing or a fall back to idle       | Needle drop (for the state)                   |
| **Playing**        | The state of confirmed music: sustained signal that classified as music, where identification is scheduled and the playhead runs                    | In progress                                   |
| **Silence**        | The state concluded once quiet has sustained past debounce, resolving into a gap, the run-out, or stopped by how long it lasts and how noisy it was | Quiet (for the state)                         |
| **Gap**            | The silence between two tracks mid-side                                                                                                             | Pause, break                                  |
| **Run-out groove** | The silence at the end of a side (residual surface noise above the floor), distinguished from a gap only by the tracklist showing the side is over  | Lead-out, dead wax                            |
| **Stopped**        | The state after playback truly ends (the needle lifted or the platter still), where the floor learns, before quiet settles it to idle               | Paused, ended                                 |

## Identify

| Term                | Definition                                                                                                                                                                                    | Aliases to avoid                                    |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| **Identifier**      | The external service asked what a clip is, behind one interface. Its vendor is named only in that module                                                                                      | ACR, ACRCloud (outside the boundary)                |
| **Identification**  | The identifier's answer about a clip, ending in exactly one of: matched, no-match, clip-unusable, refused, unreachable                                                                        | Recognition, lookup                                 |
| **Fingerprint**     | The acoustic signature the identifier matches a clip against; its play offset, measured against the clip, is what anchors a track start                                                       | Signature, audio hash                               |
| **Confidence**      | The identifier's certainty in an identification, judged against the acceptance bars                                                                                                           | Score, quality                                      |
| **Acceptance**      | The verdict on whether an identification stands, from the confidence bars and the playhead's reach alone                                                                                      | Validation                                          |
| **Weak acceptance** | Acceptance granted below the full confidence bar, on the strength of owning the release, and only onto the tracked track or the next one                                                      | Weak match, weak fingerprint, low-confidence match  |
| **Attempt**         | One identification call counted against a track's max-attempts bound: any call that went out counts, cancelled or not; a refusal never counts; interrupt keeps the count, abandon discards it | Try, retry, budget (for the count or its remainder) |

## Playhead

| Term               | Definition                                                                                                                                                                                                         | Aliases to avoid                             |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------------- |
| **Playhead**       | The locally tracked position within the side (which track, and how far in), advanced from the tracklist between identifications                                                                                    | Cursor, position                             |
| **Anchor**         | A moment trusted to pin a track's start to the time base: a fingerprint's measured offset, or the music onset after a gap                                                                                          | Reference point                              |
| **Span**           | One track's playback being timed, from its anchored start to where its music stopped, excluding the gap that follows it: the measurement that becomes an observed duration, trusted only when fingerprint-anchored | Play span, window                            |
| **Seed**           | Adopting an accepted identification as the playhead's anchor, timed to when the clip was captured                                                                                                                  | Sync, initialize                             |
| **Resume**         | Music returning after silence, ending a gap                                                                                                                                                                        | Continue, restart                            |
| **Resume verdict** | What a resume means for the playhead (same track, advanced, verify, or re-identify), decided by how far the playhead is through the expected duration                                                              | Resume (for the verdict)                     |
| **Segue**          | Two tracks mastered to flow into each other with no detectable silence between them: invisible to gap detection, caught only by the overrun check                                                                  | Gapless segue, gapless transition, crossfade |
| **Overrun**        | The playhead passing a track's expected duration with no gap seen (a segue probably missed), triggering the track's one re-identify                                                                                | Segue miss                                   |
| **Mid-side**       | Anywhere in a side before the playhead is in the last track's tail: where quiet reads as a gap, never as run-out, and a lift is not an end of side                                                                 | In-side, mid-record                          |
| **End of side**    | The conclusion that the side's last track played out, from the playhead at the quiet ending it or from the run-out groove, never declared for an unidentified record and never by a mid-side lift                  | Side end, side over                          |

## Collection

| Term                   | Definition                                                                                                                                                                                           | Aliases to avoid         |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| **Collection**         | The set of releases the user owns, fetched from Discogs and matched against                                                                                                                          | Library, catalog         |
| **Release**            | One vinyl pressing in the collection, with its artist, title, and tracklist: what a record is resolved to                                                                                            | Album, record (for this) |
| **Tracklist**          | A release's ordered tracks, grouped into sides, each with its position and any published duration                                                                                                    | Track listing            |
| **Track**              | One entry on a release's tracklist, with a position (A1) and possibly a duration                                                                                                                     | Song                     |
| **Fetch**              | Pulling releases from Discogs into the collection: full (every release, on the cache TTL, including edits and removals) or targeted (newest additions only, when a record goes unrecognized)         | Refresh (for this), sync |
| **Match**              | The fuzzy pairing of an identification to a release in the collection                                                                                                                                | Hit                      |
| **Reading**            | One release and track an identification could be. A search answers with one per release, likeliest first and possibly none; the readings it found are held together and narrowed by what plays next  | Interpretation, guess    |
| **Published duration** | A track length Discogs lists; authoritative wherever present                                                                                                                                         | Official duration        |
| **Observed duration**  | A track length measured from a track's anchored start to where its music stopped, and cached, filling a duration the release never published, never overriding one, and never taking effect mid-play | Measured length          |

## Notify

| Term               | Definition                                                                                                                       | Aliases to avoid            |
| ------------------ | -------------------------------------------------------------------------------------------------------------------------------- | --------------------------- |
| **Playback event** | What sinks receive: playback started/ended, track started/identified/ended, the vocabulary analysis produces and notify consumes | Transition (for this)       |
| **Snapshot**       | The now-playing picture included in a playback event: release, track, position, what's up next                                   | Payload, context            |
| **Sink**           | Anything reacting to playback events (the webhook, the e-ink display) behind the plugin interface                                | Listener, handler, consumer |
| **Webhook**        | The JSON POST a sink delivers on every playback event                                                                            | Callback, notification      |

## Facts

| Term       | Definition                                                                                                                                                | Aliases to avoid           |
| ---------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------- |
| **Fact**   | The one sentence a side ending is given, and the shape that wrote it                                                                                      | Trivia, fun fact, blurb    |
| **Shape**  | One rule that produces a kind of fact: what must be true for it to fire, and the sentence it writes when it does                                          | Template, rule, generator  |
| **Group**  | What a fact is about (the side that played, the side ahead, the record, the shelf, the archive), which is what the ranking rotates over                   | Category, kind, type       |
| **Rarity** | How few records a shape can speak about, which is what orders two shapes that both fired; declared per shape and measured with `scripts/facts.py --rates` | Weight, score, priority    |
| **Fires**  | A shape finding its criteria met on this side ending, and so producing a fact                                                                             | Matches, triggers, applies |

## E-ink display

| Term         | Definition                                                                                                                   | Aliases to avoid             |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| **Screen**   | What should be shown, parsed once from an event: a card, a status, a held screen, or blank                                   | Page, view                   |
| **Frame**    | A screen rendered to panel pixels, quantized to four gray levels                                                             | Image, bitmap                |
| **Strip**    | The full-width, strictly black-and-white run of rows whose ink only grows: the only shape a partial refresh may be asked for | Band, stripe, region, window |
| **Refresh**  | Driving the panel to a new frame: full (with flash) or partial (the strip alone)                                             | Update, redraw               |
| **Waveform** | The panel's per-transition drive sequence (bilevel or 4-gray), which determines how a written bit becomes ink                | —                            |

## Journal

| Term        | Definition                                                                                                                                                    | Aliases to avoid             |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| **Journal** | The append-only JSONL account of one session (one file per record played, not per process) on the time base. Every terminal log line is one entry's rendering | Log (for the files), segment |
| **Entry**   | One JSONL line of a journal: a frozen dataclass with its own log level and terminal rendering                                                                 | Record (for this), log line  |
| **Prune**   | Deleting old journal files, unnamed ones first, to keep the directory bounded                                                                                 | Cleanup, rotation (for this) |
| **Example** | A real session captured in journal format under `examples/`, plus the truth entries a journal cannot hold; replayed as a test                                 | Fixture (for the artifact)   |
| **Truth**   | What was actually playing during an example (every answer the identifier gave, and the reviewed track starts), which a journal cannot record about itself     | Ground truth, expected       |

## History

| Term           | Definition                                                                                                                             | Aliases to avoid                 |
| -------------- | -------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| **History**    | The append-only account of what was listened to across every session, one file per month, never pruned: the archive the analytics read | Log, scrobbles, library          |
| **Listen**     | One track played, from its anchored start to its end, as one line of the history                                                       | Play, spin, scrobble, play count |
| **Correction** | Rewriting a listen already on disk, because an identification arrived naming a moment inside it after it was written                   | Backfill, amend                  |

## Coordinate

| Term           | Definition                                                                                                                                                                                                                                                       | Aliases to avoid                                        |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| **Hold**       | Keeping something back until what happens next resolves it: a run-out event until it persists, an unrecognized identification until the collection grows, the journal across a needle drop                                                                       | Defer, suspend, queue                                   |
| **Settle**     | The resolution of a hold, decided by what happened next: held entries land in the right journal, a held run-out confirms or is suppressed, a held identification re-matches or gives up                                                                          | Flush, resolve, release (that names the Discogs entity) |
| **Generation** | A monotonic counter versioning mutable state, always qualified by its owner: the session's (stamped by offloaded work at submit, and a move by apply drops the result) or the collection's (moved by membership change, and what a held identification waits on) | Epoch, version                                          |

## Relationships

- A **Process** spans any number of **Sessions**; a **Session** is the playing
  of one **Record** and is captured by exactly one **Journal**
- A **Record** holds **Sides** of exactly one **Release**, though a release may
  span several records; a **Side** holds one or more **Tracks**
- A **Side** begins at a **Needle drop** and ends at a **Run-out groove**; the
  drop puts the turntable in **Needle down** until music confirms or it falls
  back to idle
- A **Session** holds one **Playback** per time a side goes on; each begins at a
  **Needle drop** and ends when the turntable returns to idle, whether or not
  music ever confirmed
- A **Clip** produces one **Identification**; an accepted one **Seeds** the
  **Playhead** at an **Anchor**
- An **Identification** matched against the **Collection** gives one **Reading**
  per **Release** it could be; the **Playhead** holds them all against one
  **Anchor** until a **Track** only one of them has settles it
- An **Identification** costs at most one **Attempt**, counted per **Track**
  against the max-attempts bound, and a **Match** ties it to a **Release** in
  the **Collection**
- An **End of side** is declared only through the **Playhead**: no
  **Identification** means no end of side, and no **Run-out groove** either
- A **Span** runs from one **Anchor** to the next; only one whose start a
  **Fingerprint** measured settles into an **Observed duration**, which reaches
  the **Tracklists** only when the collection's **Generation** moves, never
  mid-play
- A **Transition** becomes a **Playback event**, which every **Sink** receives
  with its **Snapshot**
- A **Needle drop** **Holds** the open **Journal** until what plays next
  **Settles** it
- A **Track** played produces one **Listen** in the **History**, and a
  **Playback** one line of its own, so a record nothing identified is still
  recorded
- Every **Generation** is named by its owner: the session's guards playback, the
  collection's guards membership, and offloaded work must stamp or wait on the
  right one
