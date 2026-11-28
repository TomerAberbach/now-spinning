# What a side ends with

When a side ends, Now Spinning tells you one thing about the record: where a
track turns up again, how the side ahead compares, where the record was pressed,
how often it has gone on. The sentence is a **fact**. Every place a side ending
is shown receives it: the [e-ink panel](eink.md) shows it under the last track,
and the [webhook](webhook.md) includes it. A side ends as
[the playhead](playhead.md) determines.

Turn it on with `[facts] enabled`. Facts rank the record against the collection
and the [listening history](history.md), so `[history] enabled` is required. A
config with facts and no history is refused at startup.

## When a fact is told

A fact is told at the end of every side, the last side of the record included. A
side ends when the run-out, the silence at the end of the side, is heard or the
record ends. Lifting the needle mid-side ends no side, so no fact is told.

A record in doubt gets no fact. One performance pressed on two records in the
collection leaves the playhead holding both until a track only one of them has
settles it. A side that ends before then is named for the likelier record, and a
fact about it could be about a record that did not play.

```mermaid
flowchart TD
    E[A side or record ends] --> S{Settled on one record?}
    S -- no --> N[No fact]
    S -- yes --> R{Is the record in the collection?}
    R -- no --> N
    R -- yes --> F[Every shape is asked, the ranking picks one]
    F --> T{Any shape applied?}
    T -- no --> N
    T -- yes --> Told[The fact is told and written to the history]
```

## What a fact refuses to say

**Nothing the sleeve says.** A listener flipping the record can read the label,
the catalogue number and the year off it. The year a reissue was recorded and
the plant that pressed it are not on the sleeve, so those are told.

**Nothing they just heard.** What remains after a side is what hearing it could
not tell them: where the side stands against the collection, and who is on it
that the sleeve leaves out.

**Nothing about the time before the history began.** A record with no listen in
the history was played at some unknown moment before the window opened, or not
at all. Nothing distinguishes those, so no fact says "never", "ever", "first" or
"yet", and every count and wait states the window it was measured over: "Played
9 times since March 2024". A history younger than a month states the day it
began rather than the month, because a month name claims the weeks before it.

**No verdict on a measurement.** A fact states what was measured. A threshold
written into a sentence would be wrong for every record it was not tuned on.

## The groups and their shapes

A **shape** is one kind of sentence, with a condition for when it applies. Each
shape belongs to one **group**, by what it is about. The ranking rotates over
the groups.

The shapes that compare the record to the rest of the collection apply only once
the collection holds at least 20 masters, because "the longest side in the
collection" means little among five. Pressings of one master count once. Another
pressing of the same master is the same record, so no shape compares the record
with it. A compilation is named by its title alone, because Discogs credits it
to "Various".

### `played`: the side that just played

| Shape                | Example                                                                        |
| -------------------- | ------------------------------------------------------------------------------ |
| `longest_side`       | You just heard the longest side in the collection                              |
| `longest_track`      | "Sister Ray" is the longest track in the collection, at 17:28                  |
| `shared_title`       | "Caravan" is also on Duke Ellington's "Indigos"                                |
| `one_writer`         | Joni Mitchell wrote every track on that side                                   |
| `side_scoped_player` | Only that side credits Chet Baker                                              |
| `uncredited`         | Paul McCartney plays drums on "Back In The U.S.S.R.", uncredited on the sleeve |

A shared title is claimed only for a distinctive one: a title shorter than six
letters, or a generic one such as "Intro" or "Theme", collides by chance. One
writer is claimed only when every track on the side credits the same single
writer. A side written by a partnership names nobody, because naming one of them
credits the wrong half.

The longest side or track is claimed only when every other side and track in the
collection has a listed duration, because an untimed one may be the longer.

An uncredited player is told only for a role Discogs's
[credits list](https://www.discogs.com/help/creditslist) files under instruments
or vocals: "plays" for an instrument, "sings" for a voice that sings. A group
listed as an instrument, such as an orchestra, and a voice that does not sing,
such as rap or whistling, are not told. A role missing from the list is not told
either, so a role Discogs added since the last copy stays silent until the copy
is fetched again:

```bash
uv run python scripts/credit_roles.py               # fetch the page
uv run python scripts/credit_roles.py saved.html    # where Discogs refuses it
```

### `ahead`: the side still to come

The side ahead is the next one in tracklist order, which in a set of two records
may be on the other record.

| Shape                | Example                                                   |
| -------------------- | --------------------------------------------------------- |
| `side_gone_cold`     | Side B has not come round since March 2025                |
| `side_imbalance`     | Side A has gone on 6 times to side B's 2 since March 2024 |
| `reprise_ahead`      | "Wasted Time" comes back on side D                        |
| `guest_ahead`        | Ry Cooder turns up on side B                              |
| `long_track_ahead`   | Side B holds the longest track on the album, at 11:03     |
| `side_shape_ahead`   | Side B runs 4:10 longer than side A                       |
| `shared_title_ahead` | "So What" is on side B and on Miles Davis' "Kind Of Blue" |

### `record`: where and when it was made

| Shape                   | Example                                                   |
| ----------------------- | --------------------------------------------------------- |
| `released_then_pressed` | First released in 1959, pressed in 2021                   |
| `plant_distance`        | Pressed at Pallas, 412 miles from here                    |
| `studio_distance`       | Recorded at Van Gelder Studio, 3,451 miles from here      |
| `plant`                 | Pressed at Pallas                                         |
| `studio`                | Recorded at Van Gelder Studio                             |
| `same_plant`            | Pressed at the same plant as Nina Simone's "Pastel Blues" |
| `same_studio`           | Recorded where John Coltrane's "Blue Train" was           |

A plant or studio is named only when the release credits exactly one. The
distance shapes need `[home] latitude` and `longitude`, and write the distance
in the `units` the config sets.

### `collection`: this record against the rest

| Shape              | Example                                                       |
| ------------------ | ------------------------------------------------------------- |
| `style_isolate`    | The only Bossa Nova record in the collection                  |
| `earliest_release` | First released 4 years before anything else in the collection |
| `artist_depth`     | One of 5 Bill Evans records in the collection                 |
| `arrived_together` | Arrived within a week of Chet Baker's "Chet Baker Sings"      |

The earliest first release is claimed only with a margin of at least two years,
because a year apart is two records from the same era, and only when Discogs
dates every release in the collection, because an undated one may be the older.
The year is when the music first came out, which may be years after its
sessions: the master's on Discogs, or the pressing's where Discogs lists no
other version.

### `history`: what the listening history has recorded

| Shape                 | Example                                                          |
| --------------------- | ---------------------------------------------------------------- |
| `play_count`          | Played 9 times since March 2024                                  |
| `return_after_a_wait` | Back on after 5 months; last played April 2025                   |
| `longest_wait`        | Its longest wait between plays since March 2024                  |
| `time_of_day`         | 4 of its 5 plays since March 2024 started after noon             |
| `most_played`         | Your most played record since March 2024                         |
| `milestone`           | The 50th side on the turntable since March 2024                  |
| `tenure`              | In the collection since June 2019. Played twice since March 2024 |

A **play** is the record put on, however many of its sides went on within an
hour of each other. The same record put on again after dinner is a second play.
A side counts only once one of its tracks played for half its duration or 4
minutes, whichever is shorter, after the needle drop. That is the rule
[Last.fm](https://www.last.fm/api/scrobbling) scrobbles by, so a side lifted a
minute in is no play. A track shorter than 30 seconds never counts. A track the
tracklist gives no duration counts where it played through to the next track or
the run-out, and otherwise after 4 minutes. A time of day is read on the clock
in the room.

The sides of this record already played tonight are cut before a history shape
counts, so a count states what happened before tonight rather than what the
listener just heard. A wait is measured from the last play before tonight to the
moment the side ended.

## What decides which fact

Every shape is asked, and the ones that apply are ranked. The first wins.

1. **A shape already told about this record goes behind everything else** for
   180 days. The same sentence twice about the same record reads as a panel that
   has run out of things to say. A shape told after an earlier side of the same
   play is left out, and the side ends with no fact rather than repeat one
   within the play.
2. **The group used least recently comes first.** Groups are ordered by when
   each was last used rather than by how often, so a group that fired twice a
   year ago is not buried under one that fired last night. A group never used
   comes before every group that has been.
3. **The rarest shape comes first.** Each shape declares a **rarity**: how few
   side endings in a collection it applies to, from 0 to 1. A sentence true of
   half the collection reads as filler, and one true of two records reads as a
   discovery.

The first two steps read what was told before, so the history keeps a `fact`
line beside the listens for every fact a side ending went out with.

## Distances

"Pressed at Pallas, 412 miles from here" needs two things the release lacks. The
release credits the plant, the plant's Discogs page contains a street address,
and that address is turned into a point through
[Nominatim](https://nominatim.org). Where the page lists several addresses, such
as a client centre and a warehouse, the first is used. Where the page lists no
address, the place its description gives after "located at", "located in",
"based in" or "studio in" is used instead, so a description that names a place
only as a genre or in a history places nothing. An address that finds nothing is
asked again with its street dropped, but never as a country alone, and a street
found outside the postcode the address names is passed over. The point is kept
in the cache directory. A pressing plant does not move, so a company is looked
up once in the life of an install. One ending spends twenty seconds at most
looking companies up, and stops after three look-ups in a row fail. A company
left unasked is looked up at the next ending.

```mermaid
flowchart TD
    C[A plant or studio the release credits] --> K{In the place cache?}
    K -- placed --> M[Distance in the config's units]
    K -- unplaceable --> P[The sentence without a distance]
    K -- not yet asked --> L[Fetch the address, geocode it]
    L -- a point --> M
    L -- no address, nothing geocoded --> U[Remembered as unplaceable] --> P
    L -- lookup failed --> R[Left unasked, tried again next time] --> P
```

Everything here fails closed. A plant with no address, a
[geocoder](https://en.wikipedia.org/wiki/Address_geocoding) that answers
nothing, or no `[home]` set leaves "Pressed at Pallas", the sentence that would
have been told anyway.

## Checking it without a turntable

Every shape is a function of the record, the side that ended, the collection and
the history, so what a side would say can be asked offline from the collection
cache and the history directory of an install:

```bash
uv run python scripts/facts.py                    # the first five records
uv run python scripts/facts.py --all              # every record, every side
uv run python scripts/facts.py --release 13310956 # one record
uv run python scripts/facts.py --rates            # how often each shape applies
```

Each side prints its top three facts with the shape that made each. `--top`
changes how many. Each side is asked as if it ended now, having gone on then, so
the history shapes are measured too. `--rates` reports, for every shape, how
many side endings it applies to, and what rarity that suggests beside the rarity
the shape declares. `--config`, `--collection` and `--history` point the script
at another install, another collection cache, or another history directory.
Durations, works and places come from the install's own caches whichever
collection cache is read, and nothing is looked up.

## Appendix: in the code

- `now_spinning/facts/`: the shapes and the ranking (`__init__.py`), the context
  a shape reads (`fact.py`), one module per group (`played.py`, `ahead.py`,
  `record.py`, `collection.py`, `history.py`) and the title comparison
  (`titles.py`). `roles.py` reads `roles.json`, the copy of the credits list
  that `scripts/credit_roles.py` writes, and `played.py` decides which headings
  are played or sung. A shape is a function from a `FactContext` to a sentence
  or `None`, listed in its module's `SHAPES` with its group and a rarity from
  `scripts/facts.py --rates`. A shape that would be false is never built rather
  than built and filtered, and its sentence must fit two wrapped lines on the
  panel with at most one number in it.
- `now_spinning/notify/fact_finder.py`: `CollectionFactFinder` builds the
  context from the collection and the history and ranks the facts, both on a
  thread.
- `now_spinning/notify/endings.py`: `EndingEnricher` attaches the fact to a
  settled `SideEnded` or `RecordEnded`, swallows a finder that raised, and
  journals the fact told once every answer for the ending is in.
- `now_spinning/place.py`: `Place`, `Geography` and the haversine distance.
- `now_spinning/collection/places.py` and `geocode.py`: the place cache
  (`places.json` in the cache directory), `PlaceLocator`, which looks companies
  up and keeps the cache, and `NominatimGeocoder`.
- `now_spinning/notify/history.py`: `HistorySink` writes the `fact` line from
  the ending it receives.
- `now_spinning/history/lines.py` and `reader.py`: the `fact` history line and
  `ToldFacts`, what the ranking reads back.
- `now_spinning/config.py`: `FactsConfig`, the validator that refuses `[facts]`
  without `[history]`, and `HomeConfig`.
- Journal entry kinds: `facts.told`, `facts.nothing`, `places.unresolved`,
  `places.lookup_failed`, and `offload.timed_out` with `task` set to `places`.
- Tests: `tests/facts/`, `tests/notify/test_fact_finder.py`,
  `tests/notify/test_endings.py`.
