# The playhead

The playhead is the tracked position within a side: which track is playing and
how far into it the needle is. [Identification](identification.md) is asked once
per track, and the playhead does everything between answers. It advances along
the tracklist when a gap proves a track change, reports what is playing, tells
[the turntable](turntable.md) when the side is about to end, and determines
which gaps are real and which are quiet passages inside a track. When it cannot,
it asks the identifier. Its positions are measured on the time base, the clock
[the journal](journal.md) records, and its track durations come from
[durations](durations.md).

## The anchor

An anchor is a moment trusted to pin a track's start to the time base.
Everything the playhead reports is measured from it: the offset into the track
is now minus the anchor.

An accepted identification seeds the playhead, and the seed places the anchor
from what the identifier measured. The identifier answers with a play offset:
how far into the track the clip had reached at the end of the region it matched.
The anchor is that end minus the play offset. The end of the matched region is
worked out from the moment the clip was captured, never from when the reply
arrived, because the reply arrives a round trip later. Anchoring to the reply
would push every track start later, and with it every duration measured from
one.

A seed adopts the identifier's
[fingerprint](https://en.wikipedia.org/wiki/Acoustic_fingerprint) as proof of
where the track began only when the identification is the track itself, or the
first part of a medley the track is. A later part of a medley is measured from
the medley's start, an unknown distance from the track's own start, so it
anchors the playhead and proves nothing about the start.

## Durations

The playhead trusts a duration by where it came from.

- A **published** duration is one the tracklist lists, or one observed on this
  pressing earlier and overlaid on the tracklist. It proves where the track
  ends.
- A **seeded** duration is the identification's own duration, adopted when the
  tracklist lists none or lists one learned from another pressing. On the side's
  last track it also replaces a published one that the playhead and the play
  offset are past.
- A **learned** duration is one a pressing filed on MusicBrainz lent the
  tracklist.

A seeded or learned duration arms the timing model and proves nothing about
where this pressing's track ends, because the identifier or the other pressing
may hold a different edit of the track. The seeded one displaces a learned one
on the track the identifier fingerprinted. A medley is never seeded, because the
medley's duration is the whole medley's, not the track's.

## Readings

An identification found in the collection yields one reading per release it
could be on: the same performance on two pressings the user owns, say. The
playhead holds every reading against one anchor and reports the likeliest. Two
tracks of one record are always one reading.

```mermaid
stateDiagram-v2
    [*] --> Several: seeded with several readings
    Several --> Several: resume, ask to re-identify
    Several --> One: an identification only one reading explains
    Several --> One: a fourth boundary, likeliest stands
    [*] --> One: seeded with one reading
```

Each identification narrows the readings: a reading that cannot explain the new
track, because the track is neither the tracked one nor the one after it on that
release, is dropped. A boundary is a gap proved to be a track change. While more
than one reading remains, a boundary asks the identifier to re-identify rather
than advancing along a tracklist, since which tracklist to read is the question.
At the fourth boundary the likeliest is taken as right. An identification naming
the same releases again narrows nothing, so the boundaries already spent still
count.

The playhead is settled when one reading remains. Only then may anything be
written down against it. The journal is named for the record only once settled,
and every event states whether the playhead is settled, so a sink, anything that
reacts to events, can hold back what it would otherwise record. When the
readings settle by giving up, the track the sinks hold is reported again as a
correction, before any event about its ending goes out.

## The side expectation

Every step, the playhead tells the turntable where the tracked track stands.

- **At the end of the side.** The tracked track is the side's last, and either
  it has no duration or it is at least 80% played. The turntable arms its
  run-out rule on this.
- **Near the end of a track.** At least 80% of the tracked track's duration has
  played. The turntable arms a looser gap rule on this, for fades that never
  reach quiet.

When several readings are held, the end of the side needs every reading to
agree, because a wrong side end would end the side. Near the end of a track
needs any reading, because it arms a rule whose catch a resume still has to
prove. With no track identified, the playhead passes neither.

## Resumes

A resume is music returning after a gap. The turntable reports a gap when the
music goes quiet mid-side, but a quiet passage inside a track looks the same as
the gap between two tracks. So a gap is held rather than announced, and the
resume settles what it was by how much of the expected duration has passed when
the music returns.

```mermaid
flowchart TD
    R[music resumes] --> D{a duration?}
    D -- none --> S1[spurious, verify]
    D --> F{fraction played}
    F -- "under 50%" --> S2[spurious]
    F -- "50% to 95%,\nend proven" --> S3[spurious, verify once]
    F -- "50% to 95%,\nend unproven" --> V[undecided, verify]
    F -- "95% or more,\nend proven" --> A[real: advance]
    F -- "95% or more,\nend unproven" --> U[undecided: arbitrate]
```

A track's end is proven where its duration is published and its anchor is the
track's own start, which a later part of a medley's is not.

**Spurious.** The quiet was a rest inside the track. The held gap is dropped,
nothing is announced, and the playhead stands. Where the quiet reached the noise
floor, the needle was lifted and put down again, perhaps elsewhere, so the
identifier is asked to verify the track as in the next case.

**Spurious, verify.** A quiet tail reads as a gap well before the track's end,
so the gap is treated as spurious and the identifier is asked to verify the
track. Where the end is proven a track gets one verify: once the identifier has
confirmed the track, a further resume in this band asks nothing. With no
duration, every resume asks. Where the identifier answers with a different
track, the playhead is corrected.

**Real, advance.** The track ended. The playhead advances to the next track on
the tracklist, anchored where the music came back. A local advance is no
identification: nothing of the track before, no fingerprint and no seeded
duration, is kept for the next track. Where the next track has no duration, the
identifier is asked once to supply one. Where the tracked track is the side's
last, the playhead stays put, because past the last track is the run-out and a
playhead already on the next side would leave it undetectable. The gap is
announced as real and the identifier is asked to re-identify.

**Undecided, verify.** The track's end is unproven, so this pressing's track may
end well before the expected one. The gap and the resume are held until the
identifier answers. Both go out where it names another track, and both are
dropped where it confirms the track, never answers, or another silence or the
playback's end comes first. Every resume in this band asks.

**Undecided, arbitrate.** The duration itself is suspect, so the identifier
arbitrates, and until it answers both the gap and the resume are held. The
identifier is told to prefer the next track. Before any identification has
seeded the playhead, every resume is undecided, and there the identifier's play
offset settles it: a start that reaches back past the gap's onset proves the
track was already playing.

## Holding a gap

While a gap is held, the events for it wait. What settles the hold decides
whether they go out, back-dated to when they happened, or are dropped.

```mermaid
stateDiagram-v2
    [*] --> Held: playing goes quiet
    Held --> Held: quiet again while holding
    Held --> Dropped: resume, spurious
    Held --> Settled: resume, real
    Held --> Arbitrating: resume, undecided, arbitrate
    Held --> Verifying: resume, undecided, verify
    Verifying --> Settled: different track
    Verifying --> Dropped: anything else
    Held --> Settled: silence escalates
    Arbitrating --> Dropped: same track confirmed
    Arbitrating --> Settled: different track, or gave up
```

A fresh silence while holding folds into the original gap, so a quiet next track
cannot push the arbitration back each time it flaps. A call to the identifier
that was out when the gap began is cancelled, and it is scheduled again with its
attempt count intact.

Arbitration ends when the identifier confirms the same track, and both events
are dropped as a quiet passage. It ends when the identifier names a different
track, or a track that started after the gap, and both events go out with the
corrected playhead. Or it fails: after three failed attempts the held events go
out as they were rather than minutes late, and a later identification corrects
the track. A track whose attempts run out releases them the same way.

Silence escalating past a gap, into a run-out, a stopped platter or a lifted
needle, proves the gap was real. The held gap goes out first, then the ending.

## Overrun

An overrun is the playhead passing a track's duration with no gap seen. While
the turntable is playing, the tracked track has a duration and no call to the
identifier is scheduled, an offset more than `max_overrun_s` past the duration
schedules one re-identify. Each track gets one overrun check, the side's last
included, because a playhead advanced onto the last track too early has no other
way back. The clip for the re-identify begins where the track should have ended,
so it holds the track that followed and none of the fade before it.

## The end of a side and of a record

Whether a track ending also ends the side is read where the track ends.

| What ends the track                        | What it proves                                                                                                       |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------- |
| A gap that turns out to be the side's last | The side's end, where the gap happens rather than at the run-out behind it                                           |
| A needle lifted mid-side                   | The track's end and nothing more                                                                                     |
| A run-out                                  | The side's end on its own, whatever the playhead expected: the needle reaches one only by playing off the last track |
| Anything, on a record nothing identified   | Nothing. There is no playhead, so neither the side end nor the record end is detected                                |

The record ends when a side ends and the tracked track is on the record's last
side, however much of that track the playhead counted. On a tracklist with no
side letters, only the last track is known to be on the last side. After a
run-out, the side is read once the run-out settles, because an answer may arrive
while it is held. The playback's ending repeats what the track's ending
recorded, so a sink suggesting what to put on next can tell a flip from a record
finished.

With several readings held, only a run-out ends the side where the readings
disagree, and the record ends only where every reading is on its last side.

## Reset

The playhead is reset when the turntable returns to idle, when the needle drops
again from stopped without passing through idle, and when music follows a
settled run-out, because what goes on next may be another record. A reset drops
the anchor, the readings and the boundaries spent, moves the session generation
on so that any answer still out is dropped as stale, and drops any held
identification. A gap between tracks resets nothing.

## Appendix: in the code

- `now_spinning/analyze/playhead.py`: the anchor, the readings, the resume
  verdicts (`_RESUME_MIN_PLAYED_FRACTION`, `_RESUME_CONFIDENT_FRACTION`,
  `_NEAR_END_FRACTION`, `_MAX_UNSETTLED_BOUNDARIES`), the side expectation, and
  `DurationSource`
- `now_spinning/analyze/holds.py`: the held gap and the held run-out
- `now_spinning/analyze/album_session.py`: applying a resume, arbitration, the
  overrun check, and the reset
- `now_spinning/analyze/playback_reporter.py`: stamping side and record endings
  before the reset, and the unclamped offset in a now-playing snapshot
- `now_spinning/analyze/identify_scheduler.py`: `Identified.measured_at`, the
  moment the play offset was measured at
- `now_spinning/generation.py`: the session generation the reset moves
- `now_spinning/config.py`: `IdentifyConfig.max_overrun_s`
- Journal entry kinds: `playhead.seeded`, `playhead.resume`,
  `playhead.unsettled`, `playhead.settled`, `playhead.overrun`,
  `playhead.reset`, `gap.held`, `gap.continued`, `gap.arbitrating`,
  `gap.dropped`, `gap.settled`
- Tests: `tests/analyze/test_playhead.py`,
  `tests/analyze/test_album_session.py`,
  `tests/analyze/test_playback_reporter.py`
