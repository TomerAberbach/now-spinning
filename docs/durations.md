# Track durations

A track's duration is what lets [the playhead](playhead.md), the tracked
position within the side, follow a side between identifications: it sets when
the track should end, so silence near that moment is a gap before the next track
and silence well before it is a rest inside the track. Discogs lists a duration
for many tracks and none for many others. Durations fill the progress bar on
[the panel](eink.md), and the caches and the MusicBrainz learning pass are in
[the collection](collection.md).

## Kinds of duration

A track takes the first kind it has, in this order, except where a seeded
duration replaces another on the last track of a side:

| Kind      | What it is                                                                                                  | Taken when                                                     |
| --------- | ----------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------- |
| Published | The duration Discogs lists on the tracklist                                                                 | Discogs lists one, and nothing observed contradicts it         |
| Observed  | One the process measured on this pressing, from one identified track start to the next, and kept in a cache | Discogs lists none, or three contradict its one by over 5%     |
| Seeded    | The identification's own length, adopted for the rest of that playback                                      | Discogs lists none and nothing was observed                    |
| Learned   | One MusicBrainz lists for another pressing under the same master                                            | The track has none of the others, with `[musicbrainz] enabled` |

On the last track of a side, a seeded duration replaces a published or observed
one when all of these hold:

- The playhead and the play offset are past the published or observed duration.
- The play offset is inside the identification's own duration.
- The identification's duration is more than 5% longer.

A hidden track at the end of a side can meet them. Earlier on a side the
published or observed duration stands, because it proves that the next gap is a
track change. A seeded one would leave that to the identifier.

A seeded duration is never adopted where the identification was a medley and the
track one of its parts, because the medley is a longer performance than the
track.

## What a duration proves

Every kind of duration arms the timing model: the playhead uses it to judge a
gap, to expect the side's end, and to fill the progress bar. Only a published or
observed duration proves where the track ends, because a seeded or learned
duration may be another edit's.

| Duration  | Arms the timing model | Proves the track's end |
| --------- | --------------------- | ---------------------- |
| Published | yes                   | yes                    |
| Observed  | yes                   | yes                    |
| Seeded    | yes                   | no                     |
| Learned   | yes                   | no                     |

An observed duration is laid over the tracklist before matching and tracking
run, so the playhead treats it as a published one. When music resumes after a
gap past half of a track's seeded or learned duration, the playhead holds the
gap until the identifier answers, because this pressing's track may end well
before that duration.

## Observing a duration

A track span is one track's timed playback, from the moment its start was pinned
to the moment the next track's start was. A span that closes cleanly becomes an
observed duration.

```mermaid
stateDiagram-v2
    [*] --> Open: a track starts
    Open --> Open: re-identified on the same track
    Open --> Observed: the next track starts, cleanly
    Open --> Discarded: playback ends, or a condition fails
    Observed --> [*]
    Discarded --> [*]
```

A span opens when a track starts, whether an identification seeded it or the
playhead advanced onto it locally, and closes when the track after it starts, so
it takes in the gap between them. A local advance starts the next track where
the music came back. A fingerprint anchor up to five seconds before the music it
came with is the silence the identifier's reference track opens with, so the
span starts, or closes, at the music instead. That holds where the music
followed a lead-in: a gap, or a second or more of groove after the needle
landed. An anchor further back, or one before music the needle dropped straight
into, is a needle drop partway into the track, and stands. Only a span that
meets every condition is observed. Each failed condition is journaled with its
reason.

- A [fingerprint](https://en.wikipedia.org/wiki/Acoustic_fingerprint) pinned the
  span's start. A start the playhead placed by counting forward from an earlier
  track proves nothing.
- The track that started next is this track's successor on the tracklist. A span
  that ends on some other track measured a skip.
- Neither the start nor the end is more than ten seconds before the gap the
  level trace shows. Such an anchor is another edit's offset.
- The measurement is between thirty seconds and forty minutes.
- The track is not the last of its side. The side's last track ends in the
  run-out, and a fade into the run-out is measured short however the span
  closes.

A span is discarded whenever playback ends before the next track starts: the
needle lifts, or the side runs out.

## The observed-duration cache

An observation is appended to `durations.json` under the release and the track's
position. The cache keeps the last nine observations per track, and the duration
used is their median, so observations of a pressing since replaced, or a Discogs
entry since corrected, are outvoted by newer ones.

The cache overlays the tracklist when the collection is loaded, and again when a
fetch replaces it or a learning pass learns something, never on an observation.
An observed duration fills a track that Discogs lists no duration for. Once the
track has three observations, so one bad span cannot carry the median, their
median replaces a published duration it differs from by more than 5%, because
the observations measured this pressing. Within 5% the published figure stands,
since a span is measured from a play offset and a detected gap that are each a
second or two off. A disagreement shows up in the report either way, until
Discogs is corrected. The cache is written crash-safely, like every cache.

## Learned durations

With `[musicbrainz] enabled`, the learning pass also looks for a release whose
tracklist lists no duration for some track. It searches MusicBrainz for a
pressing under the same master, by the release's title and its first credited
artist, and takes one that lists the same number of tracks with every title
agreeing in order. Vinyl pressings are tried first, because a vinyl edit runs
shorter than a CD's.

A learned duration fills a track with neither a published nor an observed
duration. The last track of each side is never learned, for the same reason it
is never observed. What was learned, or the reason nothing was, is journaled and
kept for `[musicbrainz] cache_ttl_days` before it is looked up again.

## The durations report

```bash
uv run now-spinning durations-report
```

The report lists every track whose observed duration disagrees with Discogs,
grouped by release:

```
Miles Davis — Kind Of Blue (2825456)
  A1   So What                          observed   9:22  Discogs   9:04  mismatch
  A2   Freddie Freeloader               observed   9:46  Discogs      —  missing on Discogs
1 release(s), 2 track(s) to fix on Discogs
```

| Row      | Condition                                                                     |
| -------- | ----------------------------------------------------------------------------- |
| mismatch | The observed duration differs from the published one by more than ten seconds |
| missing  | Discogs lists no duration and the process has observed one                    |

An observed span takes in the gap after the track, and starts on a play offset
with its own noise, so a difference of ten seconds or less is measurement rather
than an error on Discogs. A learned duration counts as missing, because Discogs
lists none.

To act on a row, edit the release on Discogs and enter the observed duration,
then send `SIGHUP` to the running service so the correction is fetched before
the next [TTL](https://en.wikipedia.org/wiki/Time_to_live). Once Discogs lists
the duration, it is published and the observed figure is used only in this
report.

## Appendix: in the code

- `now_spinning/analyze/duration_observer.py`, `DurationObserver`: the track
  span, its conditions and its discard reasons. The plausibility bounds, the
  lower bound's drop to half the published duration, and the ten-second drift
  are constants there. A later identification of the same track re-pins the
  start, and one that moves it by more than the drift unanchors the span for
  good.
- `now_spinning/analyze/playhead.py`, `DurationSource` and `TrackDuration`: the
  kinds of duration, and `proven`, which only a tracklist duration satisfies.
  `_seeded_duration_ms` selects the seeded duration.
- `now_spinning/analyze/album_session.py`: opens, re-anchors, closes and
  discards spans at seeds, local advances and playback ends.
- `now_spinning/collection/durations.py`, `DurationCache`: the cache, the
  median, the overlay, and `build_report` and `format_report`. The report reads
  the collection cache, fetching first when it is older than the TTL.
- `now_spinning/collection/live.py`: the observation is written on a thread, and
  the overlay is rebuilt only when a fetch replaces the list or a learning pass
  learns something.
- `now_spinning/collection/works.py`, `durations_of`: learning durations from a
  pressing filed on MusicBrainz, at most `_MAX_PRESSINGS_ASKED` per release per
  pass. `Track.duration_learned` marks a learned duration.
- `now_spinning/collection/matching.py`, `_by_duration`: a learned duration
  ranks no reading.
- `now_spinning/collection/__init__.py`, `durations_report`, reached from
  `now_spinning/__main__.py` and declared in `now_spinning/args.py`.
- Journal entry kinds: `duration.observed`, `duration.discarded`,
  `duration.learned`, `duration.unlearned`, `duration.learn_failed`.
- Tests: `tests/analyze/test_duration_observer.py`,
  `tests/collection/test_durations.py`, `tests/collection/test_works.py`.
