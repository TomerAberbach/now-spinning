# What to play next

When a record finishes, Now Spinning suggests one to put on next: the record
that has gone longest unplayed among those most like the one that just played.

Turn it on with `[recommend] enabled` in `config.toml`. It ranks on the
listening history and writes what it suggested back into it, so it needs
`[history] enabled` too and says so at startup rather than running on nothing.

| Setting                    | Default | What it does                                            |
| -------------------------- | ------- | ------------------------------------------------------- |
| `enabled`                  | `false` | Suggest a record when one finishes                      |
| `min_repeat_interval_days` | `14`    | How long a suggested record waits before being repeated |

## When it fires

At the end of a record, not the end of a side. Side A being over means a flip,
and nothing is up for decision. The two are told apart by the tracklist alone
(see [state-machine.md](./state-machine.md)), so a record nothing identified is
never the end of a record, and nothing is suggested after it.

## What decides it

**The day a record last played**, oldest first. Not the moment: a record played
forty days ago and one played forty-one are not meaningfully different, and
ordering by the moment would put every record in a bucket of its own, where
nothing below could ever decide anything.

A record the history never saw was not necessarily never played. It was played
where nothing was watching, or not at all. So it is dated to the later of when
the history began and when it was bought, which is the most recent moment still
consistent with it never having been played. A record bought last week therefore
does not jump ahead of one last played in March.

**How like the record that just played it is**, most alike first, among the
records that last played on the same day. A shared genre or style counts for how
rare it is in your own collection: sharing Rock, which more than half a shelf
tends to carry, says almost nothing, and sharing Cool Jazz says a great deal.
Genres and styles count the same way rather than being ranked against each
other, because what separates them is how finely they cut and rarity already
measures that.

Nothing is filtered out. Requiring a shared style sounds right and is not: a
style can easily be on one record alone, and that record would have no
candidates at all. Scoring instead leaves it with a worse suggestion, which is a
better answer than none.

**What you rated it**, best first, among records nothing above separates.
Unrated ranks between a 3 and a 4, since an unrated record is one you have not
said anything about rather than one you dislike.

**What usually plays at this hour**, among records nothing above separates.
Every time a record went on within three hours of now, on any day, counted by
how the records were filed: if two thirds of what plays around nine in the
evening is filed under Jazz, a jazz record scores two thirds here. It reads the
hour in your own timezone, and it decides nothing until the history has months
in it, which is why it sits this far down.

**A shuffle seeded by the date**, for records nothing separates at all. It holds
through an evening and moves the next day, rather than naming the same record
every night until you give in and play it.

## On the panel

The e-ink display names one record, under what just finished, on the end-of-side
screen:

```
                     End of side

            LAST   A3  Solar  ·  Bill Evans Trio

           NEXT?   Chet Baker Sings  ·  Chet Baker
```

The tag asks rather than announces, because nothing says the record will go on
next. One record rather than a shortlist, because the panel is meant to be read
across a room. It is a line on the screen that was already going up rather than
a screen of its own: the side ending and the record ending arrive within a step
of each other, and a panel that drew both would flash twice to add one line.

The screen stands for `[eink] play_next_hold_s` (five minutes by default) and
then the panel blanks, because a held image burns in and nothing else would
clear this one. A needle drop replaces it at once, whether or not it was the
record suggested.

The suggestion rides on the `playback_ended` event as `play_next`, rather than
arriving as an event of its own. A record finishing and what to put on next are
one thing that happened, and carrying it there means every sink has it without
one sink having to produce events for the others.

## Not suggesting the same record forever

Declining a suggestion changes nothing about the record: it played no more
recently, it is filed the same way, you rated it the same. So a record put
forward once would be put forward every night, and the only trace that anyone
ever suggested it is the line it left behind.

A record suggested inside `min_repeat_interval_days` (a fortnight by default) is
held behind every record that was not. Held back rather than dropped, so a
window longer than the shelf still leaves something to say. Set it to 0 to
suggest whatever ranks first, however lately it was last put forward.

## What it writes

A `suggestion` line in the history, beside the listens (see
[history.md](./history.md)):

```json
{
  "v": 1,
  "kind": "suggestion",
  "started_at": "2026-08-08T21:30:00Z",
  "release": { "discogs_id": 3, "artist": "Chet Baker", "title": "Chet Baker Sings" },
  "after": { "discogs_id": 1, "artist": "Miles Davis", "title": "Kind Of Blue" }
}
```

Whether you took the suggestion is answered by the listens after it rather than
by anything in the line. `after` is null where the record that just played was
never identified.

## Checking it

`scripts/recommend.py` runs the same ranking over a collection cache and a
history with no turntable and no waiting for a record to end:

```bash
uv run python scripts/recommend.py --after 2825456 --top 5
```

Each row says whether the date is a play the history saw or only the earliest
the record could have been played, which on a young history is most of them.
