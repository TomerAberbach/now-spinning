# What a side ends with

When a side ends, Now Spinning says one thing about the record: where a song
turns up again, how the side ahead compares, where the record was pressed, how
often it has gone on.

Turn it on with `[facts] enabled` in `config.toml`. It ranks against the
collection, so it needs one. The shapes that read the listening history need
`[history] enabled` as well, and the rest work without it.

| Setting        | Default             | What it does                                     |
| -------------- | ------------------- | ------------------------------------------------ |
| `enabled`      | `false`             | Say something when a side ends                   |
| `latitude`     | unset               | Where the turntable is, for "12 miles from here" |
| `longitude`    | unset               | The same                                         |
| `places_cache` | `places_cache.json` | Where the places looked up so far are kept       |

## When it fires

At the end of every side, not the end of every record. That is the opposite of
[what to play next](./recommend.md), and on purpose: the side ahead is most of
what there is to say, and only a side that will be flipped has one.

The fact rides on the `playback_ended` event, so every sink receives it: the
e-ink panel draws it under `LAST` and `NEXT?`, and the webhook includes it as
`fact` (see [webhook.md](./webhook.md)).

## What it will not say

**Nothing the sleeve says.** A listener holding the record can read the label,
the catalogue number and the year off it while they flip. Saying those back
tells them what they are looking at. The year a reissue was *recorded* is not on
the sleeve, and neither is the plant that pressed it, so those are said.

**Nothing they just heard.** A side that has finished playing needs no summary.
What remains is what hearing it could not tell them: where the side stands
against the collection, and who is on it that the sleeve leaves out.

**Nothing about the time before the history began.** A record with no listen in
the history was not played for the first time tonight. It was played at some
unknown moment before anything was watching, and nothing can tell those apart.
So no fact says *never*, *ever*, *first* or *yet*, and every count and gap names
the window it was measured over: "Played nine times since March 2024", not
"Played nine times". The window is named no wider than it was watched, so a
history younger than a month names the day it began rather than the month, which
would claim the weeks before it.

A gap is measured from the last play the history holds to the moment the side
ended. The play in progress is written after the fact is chosen, and the sides
of it already played tonight are cut, so the last play in the history is the one
before tonight's. A milestone counts the side that just ended for the same
reason.

**Nothing about a record in doubt.** One recording pressed on two records in the
collection leaves the playhead holding both until a track only one of them has
settles it. A side that ends before that is a side of the likelier one, and a
fact about it would be about a record that may not have played, so no fact is
offered and nothing is suggested to follow it.

**No verdict on a measurement.** A fact states what was measured. A threshold
written into a sentence would be wrong for every record it was not tuned on.

## The groups

A fact belongs to one group, by what it is about. The group is what the ranking
rotates over.

| Group        | About                                          | Example                                      |
| ------------ | ---------------------------------------------- | -------------------------------------------- |
| `played`     | The side that just played                      | `"Caravan" is also on Ellington's "Indigos"` |
| `ahead`      | The side still to come                         | `"Wasted Time" comes back on side B`         |
| `record`     | The record itself, where and when it was made  | `Recorded in 1956, pressed in 2023`          |
| `collection` | This record against the rest of the collection | `The only Modal record on the shelf`         |
| `history`    | What the listening history has watched         | `Played nine times since March 2024`         |

## What decides which one

**A shape already said about this record** goes behind everything else, for six
months. The same sentence twice about the same record reads as a panel that has
run out of things to say.

**Then the group used least recently.** Ordered by when it was last used rather
than by how often, so a group that fired twice a year ago does not stay buried
under one that fired last night. Without this the side just played goes
unmentioned for weeks while the rarest shape, wherever it happens to live, wins
every time.

**Then the rarest shape.** How few records a shape can speak about is most of
what makes a fact feel like one: a sentence true of half the collection reads as
filler however well it is written, and one true of two records reads as a
discovery.

Both of the first two need to know what was already said, so a fact leaves a
line in the history the way a suggestion does. What was said is read back as
`ToldFacts` and handed to `rank` beside the `FactContext`, because only the
ranking reads it. An install with no history ranks on rarity alone and repeats
itself.

## Distances

`Pressed at Record Industry, 12 miles from here` needs two things Discogs does
not give directly. The release names the plant, the plant has a page with a
street address on it, and that address becomes a point through
[Nominatim](https://nominatim.org). The page is fetched under the same token and
pacing as a collection fetch, because Discogs counts it against the same cap.
Both answers are kept in `places_cache.json` forever, because a pressing plant
does not move.

A country is not enough for this. The centroid of the US is in Kansas and
nothing was pressed there, so a distance is only ever measured to a real
address.

Everything here fails closed. A plant with no address, a geocoder that answers
nothing, a `latitude` nobody set: each leaves `Pressed at Record Industry`,
which is the sentence that would have been said anyway. A lookup that raised, a
Discogs or a geocoder that could not be reached, leaves the same sentence and
the company unasked, so it is looked up again at the next side ending instead of
being remembered as unplaceable. A location left unset is a distance nobody can
measure rather than a feature nobody turned on, which is why it is a plain
setting and not an `enabled` flag.

## Checking it without a turntable

Every shape is a pure function of the record, the side that ended, the
collection and the history, so what a side would say can be asked offline:

```bash
uv run python scripts/facts.py --all             # every record, every side
uv run python scripts/facts.py --release 13310956
uv run python scripts/facts.py --rates           # how often each shape can speak
```

`--rates` is what the `rarity` each shape declares comes from. Re-run it when
the catalog changes or the collection grows, and move the numbers to match.

## Adding a shape

A shape is defined in the module for its group under `now_spinning/facts/`, and
is a function from a `FactContext` to a sentence or to `None`. Add it to that
module's `SHAPES` with the group it belongs to and a rarity from `--rates`.

A `FactContext` is the record, the side that ended and the collection, plus
`geography` (where the companies the record names are, and where the turntable
is, or `None` where no location is configured) and what the history has watched:
`plays` (what the history saw of each record, by release id), `began_at` (when
it started watching), `now` (when the side ended, which the play still going,
the gap just closed and the window's width are measured against) and `zone` (the
clock in the room, for a shape that says "after noon"). A shape reads only
those, and never a history or a file, so `scripts/facts.py` can build one from a
collection cache and a history directory.

Two rules. Its "fires when" has to be checkable, so a fact that would be false
is never built rather than being built and filtered. And it has to fit two
wrapped lines on the panel with at most one number in it, because a sentence
that elides is worse than the shorter one it displaced.
