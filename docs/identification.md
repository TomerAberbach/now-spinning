# Identification

Identification is how Now Spinning learns what is on the platter. It sends a
short clip of audio to an external service, the identifier, which answers with
the tracks the clip
[fingerprints](https://en.wikipedia.org/wiki/Acoustic_fingerprint) as. Each
track named is an identification. An identification is checked against
[the collection](collection.md) and either accepted, held until the collection
grows, or rejected. The identifier is asked once per track, and between answers
[the playhead](playhead.md) follows the tracklist on its own. Calls go out while
[the turntable](turntable.md) is playing, and the clip's format is described in
[the audio signal](audio-signal.md).

## When the identifier is asked

A call to the identifier is scheduled with a due time. It goes out at the first
step past that time, once `min_clip_s` of music has played and no other call is
out.

| What schedules a call    | When it is due                                            |
| ------------------------ | --------------------------------------------------------- |
| A needle drop            | `min_clip_s` after the music starts, so the clip is music |
| A resume with a question | `min_clip_s` after the music returns                      |
| An overrun               | `min_clip_s` past the track's expected end                |
| A failed attempt         | Later, each wait longer than the last                     |
| A track given up on      | 75 s later, where nothing is tracked, up to three times   |
| A refusal                | After the wait the service asks for, or ten minutes       |

A resume is music returning after a gap, the silence between two tracks. The
playhead selects which question a resume raises: to verify a track change in
doubt, to arbitrate a gap it cannot judge, to re-identify when the tracklist has
run out, or to supply a duration for a track the tracklist lists none for. An
overrun is the playhead passing a track's duration with no gap seen.

A due call waits until `min_clip_s` of the music now playing has played, so the
clip holds music rather than the silence that interrupted it.

An accepted identification clears the schedule. Only a question a later resume
raises asks about the track again.

## The clip

A call sends all the music since it began, ending at the moment of the request,
up to `max_clip_s` seconds. A clip never reaches back past where the music
began, so it holds neither the needle drop nor the silence of a gap.

## Attempts

Each call to the identifier is one attempt, and a track gets `max_attempts` of
them. The first waits for `min_clip_s` of music. After a failed attempt the next
one waits `min_clip_s`, plus `attempt_interval_growth_s` for each attempt made,
up to 45 seconds or `min_clip_s`, whichever is longer. The growing wait moves
later clips past an intro that fails to fingerprint. At the defaults:

| Attempt | Wait after the last | Seconds into the track |
| ------- | ------------------- | ---------------------- |
| 1       | —                   | about 12               |
| 2       | 18 s                | about 30               |
| 3       | 24 s                | about 54               |
| 4       | 30 s                | about 84               |
| 5       | 36 s                | about 120              |
| 6       | 42 s                | about 162              |

Together the attempts span a whole track rather than its first minute. An intro
that fails to fingerprint costs one attempt, and the later ones send clips from
past it.

A turntable or a pressing can play a fraction of a percent faster or slower than
the identifier's copy of a record, and a fraction of a percent is enough for
every clip of that record to fail. So the attempts take turns at a clip's
stretch, how many times longer it plays than the audio it was made from: as
played, slowed by 0.5%, then sped up by 0.5%. Slowing a clip lowers its pitch
with it, as a slower platter does. Once an answer from a stretched clip is
accepted, later identifications in that playback try that stretch first. When
the playback ends the order starts over, because the next record may play at the
identifier's own speed. The track's start is measured on the audio as played,
whatever the clip's stretch.

```mermaid
stateDiagram-v2
    [*] --> Due: scheduled
    Due --> Out: due, playing, none out
    Out --> Answered: the identifier replies
    Out --> Cancelled: a gap is held, or playback ends
    Answered --> [*]: accepted
    Answered --> Due: rejected, attempts left
    Answered --> GaveUp: no attempts left
    Cancelled --> Due: music resumes, attempts left
    Cancelled --> GaveUp: music resumes, none left
    GaveUp --> Due: nothing tracked, late attempts left
```

- **A gap held while a call is out cancels it.** The clip is from before the
  gap, and an answer about the previous track cannot be applied to a side that
  has moved on. The cancelled call still counts as an attempt. When music
  resumes on the same track, the call is scheduled again with its attempt count
  intact, or gives up there if none remain. A resume judged a real gap drops the
  cancelled call, and a question it raises about the next track gets attempts of
  its own.
- **Playback ending cancels it.** The needle lifting, the platter stopping or a
  settled run-out cancels whatever is out and clears the schedule.

An answer that arrives after what is playing has changed, because another answer
was accepted or playback ended, is stale and is discarded. It still counts as an
attempt.

When the attempts run out the track is given up on. Where nothing is tracked, up
to three late attempts follow, 75 seconds apart, because a later passage can
fingerprint where the first minutes did not. A gap drops the late attempts, and
the music after it gets attempts of its own. An accepted late attempt names the
track like any other, and a failed one settles nothing.

When the track is given up on, any events held for the answer go out as they
were. One more failed answer, other than a late attempt's, settles the album
session's journal as unidentified, unless
[the side may be the next of the record in the open file](journal.md#where-a-file-divides).

## Saved clips

With `[clips]` on, the clip of each attempt the service judged and nothing was
accepted from is saved as a WAV at the source's rate and channels, up to
`max_clips` of them. A clip that confidently named a record not in the
collection is not saved. `scripts/resend_clips.py` sends saved clips to the
service again in several variations, such as slowed, sped up, one channel alone
or a later start, each as a real call. A variation that identifies where the
clip failed is evidence for making clips that way.

## Outcomes

| Outcome           | What it means                                                                          | Costs an attempt |
| ----------------- | -------------------------------------------------------------------------------------- | ---------------- |
| **Recognized**    | The clip fingerprinted as one or more identifications                                  | Only if rejected |
| **Unrecognized**  | The service found nothing                                                              | Yes              |
| **Clip unusable** | The service could not fingerprint the audio                                            | Yes              |
| **Refused**       | The service refused the call: an exhausted quota, a rate limit, a bad key or signature | No               |
| **Unreachable**   | A network error, a server error, a timeout, or an unreadable reply                     | Yes              |

Every attempt in the cool-off would fail the same way, so a refusal puts the
identifier on a cool-off, and the call is rescheduled for when it ends. The
cool-off lasts as long as the refusal's `Retry-After` asks, or ten minutes where
it asks for nothing. A reply with an error from the service itself, or with an
undocumented code, counts as unreachable. A clip unusable and an unrecognized
clip are outcomes of the audio itself, and because a fresh clip may do better,
the next attempt is scheduled on the ordinary schedule.

## The answer

A recognized clip comes back with every identification it fingerprints as, in
the service's own ranking. That ranking measures the audio and records nothing
about the collection, so a cue from a deluxe edition can outrank the pressing on
the platter. Each identification is searched for in the collection, and the
search answers with readings: one per release the identification could be on,
likeliest first.

One identification is chosen by the first of these that separates them:

1. Found in the collection, over one that is not
2. The best title agreement
3. One for the track itself, over one for a medley the track is part of
4. Credit agreement
5. Agreement with where the playhead expects the needle to be
6. The service's confidence

What reaches the album session, the tracking of one record's playing, is an
answer. An identified answer holds the chosen identification, its readings if
any, and the moment the clip was captured. An unidentified answer holds how the
call ended.

## Acceptance

An identified answer stands or falls in three checks. Only an answer that passes
them seeds the playhead, pinning the track's start.

```mermaid
flowchart TD
    A[identified answer] --> C{confidence at the bar?}
    C -- no --> R[rejected]
    C -- yes --> F{in the collection?}
    F -- no --> H[held until the collection grows]
    F -- yes --> W{weak?}
    W -- no --> OK[accepted]
    W -- yes --> P{credit agrees, and\nwithin the needle's reach?}
    P -- yes --> OK
    P -- no --> R
```

**The confidence bar.** The service scores each identification from 0 to 100,
and the bar an identification must reach depends on how it was found.

| How the track was found                                                                                   | Bar                            |
| --------------------------------------------------------------------------------------------------------- | ------------------------------ |
| Not in the collection                                                                                     | `min_confidence`               |
| In the collection, by the title as the service gave it                                                    | `min_confidence_in_collection` |
| In the collection, by a derived form: the qualifier dropped, or searched as a title of its own            | `min_confidence`               |
| In the collection, by any form matched whole, when MusicBrainz files the title as one artist's work alone | `min_confidence_in_collection` |

The lower bar exists because owning the record is strong evidence. A derived
form must clear the full bar because each derived form admits more tracks than
the title did, while a title MusicBrainz files as one artist's work alone admits
one work however the title was formed.

**Not in the collection.** An identification that clears the bar and is found on
no release is what a record bought since the collection was last fetched looks
like. The answer is held until the collection grows, and meanwhile the attempt
counts as failed so the next one is scheduled.

**Weak acceptance.** An answer in the collection that scores below the full
`min_confidence` is weak: the lower bar confirms the release, and a weak score
still picks the wrong track of the right release easily, especially on a record
whose tracks share material. A weak answer passes two more checks.

- The credited artists must agree. Where the playhead is already on the answer's
  release, the playhead corroborates the reading and a credit agreement of 0.6
  suffices. Where nothing is tracked, or a different release is, the credit is
  the whole check and the bar is 0.8. The check is waived for a cover: a title
  matched whole that MusicBrainz files as one artist's work and nobody else's,
  where a disagreeing credit is a performer of that work.
- The track must be within the needle's reach. Where the playhead is on the
  answer's release, the reading must be the tracked track or the one after it. A
  weak answer that jumps backwards or skips ahead is rejected and the playhead
  stands. An answer clearing the full bar may fall anywhere, because a lift and
  re-drop mid-side is real, and so may any answer once nothing is tracked.

## Held identifications

A confident identification found on no release is kept rather than dropped. The
collection is asked to fetch its newest additions, at most once per
`min_additions_interval_s`, and the answer is held until the collection has
changed. When it does, the same identifications are searched for again, and a
reading found is accepted exactly as a first answer would have been: the same
bars, the same reach from the playhead, and the track's start anchored at the
moment the clip was captured rather than at the moment the second look finished.
The seed comes from the held answer while the side is still playing, with no
further call to the identifier.

A second look that finds nothing keeps the answer held for the collection's next
change. While a fetch is still promised, a newer answer found on no release
takes the held one's place. The held answer is dropped once what is playing
changes: another answer seeded the playhead, or playback ended. A gap between
tracks keeps it.

## Appendix: in the code

- `now_spinning/analyze/identify_scheduler.py`: the schedule, attempts,
  cancellation, the clip's length, the wait between attempts
  (`_MAX_ATTEMPT_INTERVAL_S`), the late attempts (`_LATE_ATTEMPTS`,
  `_LATE_ATTEMPT_INTERVAL_S`), the stretches the attempts take turns at
  (`STRETCHED`) and the two-minute bound on a whole attempt (`_TASK_BACKSTOP_S`)
- `now_spinning/audio/failed_clips.py`: the saved clips
- `now_spinning/analyze/acceptance.py`: the confidence bar, the credit check
  (`_MIN_CREDIT_AGREEMENT`, `_UNCORROBORATED_CREDIT_AGREEMENT`) and the reach
  check
- `now_spinning/analyze/resolve.py`: the collection search over an answer's
  identifications, and the ranking of what it finds
- `now_spinning/analyze/held_identification.py`: the held answer and the second
  look
- `now_spinning/analyze/album_session.py`: applying an answer, and the three
  failed attempts after which a held gap goes out (`_ARBITRATION_MAX_ATTEMPTS`)
- `now_spinning/identify/identification.py`: the identifier interface and the
  outcomes
- `now_spinning/identify/acrcloud.py`: the one identifier, the refusal codes and
  the cool-off (`_COOL_OFF_S`). The codes are those in ACRCloud's
  [error code table](https://docs.acrcloud.com/sdk-reference/error-codes)
- `now_spinning/offload.py` and `now_spinning/generation.py`: stale answers
- `now_spinning/config.py`: `IdentifyConfig`, `AudioConfig`
- Journal entry kinds: `identify.scheduled`, `identify.request`,
  `identify.returned`, `identify.unrecognized`, `identify.below_min_confidence`,
  `identify.not_in_collection`, `identify.credit_waived`,
  `identify.rejected_credit`, `identify.rejected_unreachable`,
  `identify.accepted`, `identify.gave_up`, `identify.refused`,
  `collection.awaiting_new`, `offload.stale`, `offload.timed_out`,
  `offload.failed`
- Tests: `tests/analyze/test_identify_scheduler.py`,
  `tests/analyze/test_acceptance.py`, `tests/analyze/test_resolve.py`,
  `tests/analyze/test_album_session.py`, `tests/identify/`
