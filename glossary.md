# Glossary

One word per concept, in code, journal kinds, config, docs and tests. A word in
the "Avoid" column is banned for that concept everywhere.

## Process and audio

| Term                | Definition                                                                                                 | Avoid                        |
| ------------------- | ---------------------------------------------------------------------------------------------------------- | ---------------------------- |
| **Process**         | One invocation of the service, from start to exit                                                          | Session, run, boot, launch   |
| **Run**             | The CLI's default mode: a process over a live or replayed audio source                                     | —                            |
| **Audio source**    | Where blocks come from: a device or a WAV file                                                             | Capture, input, stream       |
| **Replay**          | Running the process over recorded input: a WAV file, or an example                                         | File mode, offline, simulate |
| **Block**           | The fixed-size chunk of PCM the source delivers                                                            | Frame, buffer, chunk         |
| **Time base**       | The clock `t` every layer is given: monotonic seconds since the process began, or a replay's virtual clock | Wall clock, timestamp        |
| **Level**           | An in-band (300 Hz – 5 kHz) RMS measurement in dBFS, never broadband                                       | Volume, amplitude, loudness  |
| **Level range**     | Where a block's level falls against the bounds: quiet, groove noise, faint music, or music                 | Band (for a level)           |
| **Deadband**        | The groove noise and faint music ranges, where one block proves neither a gap nor music                    | —                            |
| **Noise floor**     | The level of quiet when nothing is left to play, learned from the audio                                    | Baseline                     |
| **Audio signal**    | Layer 1: the source measured, floored and classified, block by block                                       | Audio layer                  |
| **Classification**  | One block's verdicts: music, audible, quiet, surface noise, no signal                                      | Frame classification         |
| **Music**           | A block loud enough to call music                                                                          | —                            |
| **Audible**         | A block louder than plausible groove noise: music, or faint music                                          | Musicish, music-like         |
| **Quiet**           | One block at or below the quiet bound: a property of a moment                                              | Silence (for a block)        |
| **Surface noise**   | A quiet block above the noise floor: the needle is down                                                    | —                            |
| **At the floor**    | A quiet block within the margin of the noise floor: the needle lifted or the platter still                 | —                            |
| **Above the floor** | Louder than the floor's margin: surface noise, the deadband or music                                       | —                            |
| **No signal**       | A block of digital zeros: the source measured nothing, and the turntable takes it as no evidence           | Dropout, silence             |
| **Silence**         | Quiet sustained past a debounce: the state, and the stretch it lasts                                       | Quiet (for a stretch)        |
| **True silence**    | Silence with no surface noise: the needle lifted or the platter still                                      | Dead air                     |
| **Clip**            | The PCM excerpt sent for identification                                                                    | Sample, snippet              |
| **Recording**       | A WAV of the device's blocks for as long as asked, named after its journal, for a later replay             | Capture, dump                |

## Turntable

| Term                 | Definition                                                                   | Avoid                       |
| -------------------- | ---------------------------------------------------------------------------- | --------------------------- |
| **Turntable**        | Layer 2: the state machine over the audio signal                             | Machine, state machine, rig |
| **State**            | idle, needle_down, playing, silence, run_out, stopped                        | Mode, phase                 |
| **Transition**       | A change from one state to another, plus the music onset that proved it      | State change                |
| **Rule**             | The named condition that concluded a transition                              | Reason (for this)           |
| **Needle drop**      | The moment the needle lands                                                  | Onset, stylus               |
| **Gap**              | The silence between two tracks mid-side                                      | Pause, break                |
| **Run-out**          | The silence at the end of a side                                             | Lead-out, dead wax          |
| **Side expectation** | What the playhead tells the turntable: at the side's end, near a track's end | —                           |

## Album session

| Term                     | Definition                                                                              | Avoid                             |
| ------------------------ | --------------------------------------------------------------------------------------- | --------------------------------- |
| **Album session**        | Layer 3: the playing of one record, its sides in whatever order; one journal covers one | Album, album layer, tracker       |
| **Record**               | The physical disc, in prose and in what ends (`RecordEnded`)                            | Disc, LP                          |
| **Side**                 | One face of a record                                                                    | —                                 |
| **Playback**             | One stretch from needle drop to idle                                                    | Play, spin                        |
| **Playhead**             | The tracked position within the side: which track, how far in                           | Cursor, position, context         |
| **Now playing**          | The release and track the playhead believes in, with its anchor                         | Playing, current                  |
| **Anchor**               | A moment trusted to pin a track's start to the time base                                | Reference point                   |
| **Seed**                 | Adopting an accepted identification as the playhead's anchor                            | Sync, initialize                  |
| **Resume**               | Music returning after silence; what it proved is a resume verdict                       | Continue, restart                 |
| **Overrun**              | The playhead passing a track's duration with no gap seen                                | Segue miss                        |
| **Hold / settle / drop** | Keep something back until what follows resolves it; resolve it; discard it              | Defer, suppress, abandon, suspend |
| **Track span**           | One track's timed playback, becoming an observed duration                               | Play span, window                 |
| **Session generation**   | The counter bumped when what is playing changes; offloaded work stamps and checks it    | Epoch, version                    |

## Identify

| Term                    | Definition                                                                             | Avoid                       |
| ----------------------- | -------------------------------------------------------------------------------------- | --------------------------- |
| **Identifier**          | The external service asked what a clip is (ACRCloud, named only in its module)         | ACR, ACRCloud (elsewhere)   |
| **Identification**      | One recording the identifier named                                                     | Ident, candidate, recording |
| **Identify outcome**    | How a call ended: recognized, unrecognized, clip unusable, refused, unreachable        | Result                      |
| **Identify answer**     | What the scheduler concludes: identified (with readings) or unidentified               | Response                    |
| **Identify scheduler**  | When to ask, and the attempts, deferrals and cancellations                             | Identify, sched             |
| **Attempt**             | One call counted against `max_attempts`; `attempt` is its number, `attempts` the count | Try, retry, budget          |
| **Acceptance**          | Whether an answer stands: accepted, not in collection, rejected                        | Verdict, validation         |
| **Held identification** | An identification not in the collection, kept until the collection grows               | Rematch, unmatched          |
| **Resolver**            | Where identifications meet the collection                                              | —                           |

## Collection

| Term                              | Definition                                                                               | Avoid                       |
| --------------------------------- | ---------------------------------------------------------------------------------------- | --------------------------- |
| **Collection**                    | The releases the user owns                                                               | Shelf, library, catalog     |
| **Release**                       | One pressing's catalogue entry: artist, title, tracklist. What code holds                | Record (in code), album     |
| **Track**                         | One tracklist entry, with a position (A1) and maybe a duration                           | Song                        |
| **Format**                        | One entry of a release's vinyl as Discogs lists it: its sides, size and speed            | Disc, media                 |
| **Track ref**                     | A release id and track index: the handle passed above the collection                     | Context, prefer, key, ref   |
| **Query**                         | What the collection is asked: artist, title, duration                                    | —                           |
| **Reading**                       | One release and track an identification could be                                         | Match, candidate, contender |
| **Readings**                      | The readings a search found, likeliest first                                             | Matches                     |
| **Find**                          | The search of the collection for a query                                                 | Match (the verb)            |
| **Fetch**                         | Pulling releases from Discogs: full, or additions only                                   | Refresh, sync, pass         |
| **Cache**                         | A JSON file kept between processes: releases, durations, places                          | Store, book                 |
| **Published / observed duration** | A track length Discogs lists / one measured from a span and cached                       | Official, measured          |
| **Seeded / learned duration**     | The identification's own length / one a pressing filed on MusicBrainz lent the tracklist | Identifier's, borrowed      |
| **Place**                         | Latitude and longitude, of a company or of home                                          | Home (as a type), location  |
| **Work**                          | The composition a track is a recording of, as MusicBrainz files it                       | Song, piece (in code)       |
| **Learn**                         | Filling the work cache from MusicBrainz, a title at a time                               | Fetch (for this), enrich    |

## Journal and history

| Term                  | Definition                                                                      | Avoid                      |
| --------------------- | ------------------------------------------------------------------------------- | -------------------------- |
| **Journal**           | The JSONL account of one album session; every log line is one entry's rendering | Log, segment               |
| **Entry**             | One journal line: a frozen dataclass with a kind and a log level                | Record, log line           |
| **Level trace**       | The journal's record of every block's level, with the noise floor beside it     | Level log, meter           |
| **Journal segmenter** | What decides which file the next entries go to, names it and prunes             | Splitter                   |
| **Example**           | A real session in journal format under `examples/`, plus its truth              | Fixture                    |
| **Truth**             | What was playing during an example                                              | Ground truth, expected     |
| **History**           | What was listened to across every session, one file per month, never pruned     | Archive, ledger, scrobbles |
| **Listen**            | One track played, one history line                                              | Play, scrobble             |
| **Play**              | One putting on of a record: its sides within an hour of each other, each heard  | Spin                       |
| **Release plays**     | One release's plays in the history                                              | Played, records            |
| **Told facts**        | When each fact shape and group was last told                                    | Said                       |

## Notify

| Term                                 | Definition                                                                                                                                                      | Avoid                       |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------- |
| **Playback event**                   | What sinks receive: playback started/ended, track started/identified/ended                                                                                      | Transition (for this)       |
| **Snapshot**                         | The now-playing picture in an event                                                                                                                             | Payload, context            |
| **Ending**                           | How a playback ended: lifted, side ended, record ended                                                                                                          | End                         |
| **Event outlet / dispatcher / sink** | Where the session hands events / the outlet that fans out / anything reacting                                                                                   | Notifier, listener, handler |
| **Enrich**                           | Fill an ending in with a fact or a suggestion on the way to the sinks                                                                                           | Fill in, complete           |
| **Fact**                             | The sentence a side ending is given; a **fact shape** writes it, in a **fact group**                                                                            | Trivia, blurb               |
| **Suggestion**                       | The release to play next                                                                                                                                        | Recommendation, play next   |
| **Panel**                            | The e-ink hardware                                                                                                                                              | Display                     |
| **Screen**                           | What should be shown: card, status, blank, held, or an idle screen                                                                                              | Page, view                  |
| **Idle rotation**                    | The screens shown between records, a new one every few hours: listening, distance, trace, clock, decades, connections, collection, genres, most played, origins | Screensaver, idle mode      |
| **Night**                            | The hours the idle rotation stands still                                                                                                                        | Quiet hours                 |
| **Frame**                            | A screen rendered to pixels                                                                                                                                     | Image, bitmap               |
| **Render / draw / paint**            | Screen to frame / pixels onto an image / a frame onto the panel                                                                                                 | Update, redraw              |
| **Refresh**                          | Driving the panel: full, partial, or skipped                                                                                                                    | —                           |
| **Strip**                            | The bilevel row band a partial refresh may redraw                                                                                                               | Band, region, window        |
| **Origin**                           | A company a record credits with a **stage** of its making, and where it is                                                                                      | Location, source            |
| **Stage**                            | A step in making a record that happens somewhere: recorded, mixed, mastered, cut, plated, pressed, printed                                                      | Step                        |

## Relationships

- A **Process** spans any number of **Album sessions**; an **Album session** is
  the playing of one **Record** and is covered by exactly one **Journal**
- A **Record** holds **Sides** of exactly one **Release**; a **Side** holds one
  or more **Tracks**
- An **Album session** holds one **Playback** per time a side goes on; each
  begins at a **Needle drop** and ends when the **Turntable** returns to idle
- A **Clip** produces one **Identify outcome**; a recognized one holds
  **Identifications**, and an accepted **Identify answer** **Seeds** the
  **Playhead** at an **Anchor**
- An **Identification** found in the **Collection** gives one **Reading** per
  **Release** it could be; the **Playhead** holds them all against one
  **Anchor** until a **Track** only one of them has settles it
- A **Track span** runs from one **Anchor** to the next; only one a fingerprint
  measured settles into an **Observed duration**
- A **Transition** becomes a **Playback event**, which every **Event sink**
  receives with its **Snapshot**
- A **Needle drop** **Holds** the open **Journal** until what plays next
  **Settles** it
- A **Track** played produces one **Listen** in the **History**
