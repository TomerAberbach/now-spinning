# Suggestions

When a side finishes, Now Spinning suggests a record to put on after this one:
the record that has gone longest unplayed, among those most like the one that
just played. The **suggestion** is one record. Every place an ending is shown
receives it: the [e-ink panel](eink.md) shows it on the end-of-record screen and
on the screens it shows between records, the [webhook](webhook.md) includes it,
and the [history](history.md) keeps a line of it. A record ends as
[the playhead](playhead.md) determines.

Turn it on with `[suggest] enabled`. The ranking reads the listening history,
and the history keeps what was suggested, so `[history] enabled` is required. A
config with suggestions and no history is refused at startup.

## When a suggestion is made

A suggestion is made at the end of every side. The end of a side with another
side after it likely means a flip, so the panel keeps the suggestion off the
end-of-side screen and shows it once the side has stood its time, in case the
record does not go back on.

A record in doubt gets no suggestion. Where the playhead was holding two
pressings of one performance and no track settled which one played, the ending
is named for the likelier record, and a suggestion built on it could follow a
record that did not play.

The record that just finished is never suggested. When the collection holds no
other record, nothing is suggested.

## What decides it

Every record in the collection is scored, and none is filtered out for sharing
no style with the one that finished, so a record whose styles are its own still
has something to follow it. Each step separates only the records the steps
before it left tied, and the first record wins.

1. **A record suggested within `min_repeat_interval_days` goes last.** Declining
   a suggestion changes nothing about the record: it played no more recently, it
   is filed the same way, and its rating is the same. Without this, a record put
   forward once would be put forward every night. It is held back rather than
   dropped, so a window longer than the collection still leaves something to
   say. Set the window to 0 to suggest whatever ranks first, however lately it
   was put forward.

   A suggestion made after an earlier side of the same play holds nothing back,
   so every side of one putting on of a record suggests the same record. A play
   is the record's sides going on within an hour of each other.

2. **The day a record last played, oldest first.** The day, not the moment. A
   record played forty days ago and one played forty-one differ by nothing that
   matters. Ordering by the moment would put every record in a bucket of its
   own, where nothing further down could decide anything. Records are bought in
   batches, so a day is shared with a handful of others.

   A record with no play in the history was played before the window opened, or
   not at all.

   | Last play                                                                       | Dated to                                                                                                                                       |
   | ------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------- |
   | In the history                                                                  | The day it played                                                                                                                              |
   | Not in the history                                                              | The later of when the history began and when the record was added to the collection, the latest moment a play of it could have gone unrecorded |
   | Not in the history, while the history is empty and the record has no added date | Before every dated record                                                                                                                      |

   A record bought last week therefore stays behind one last played in March.

3. **How like the record that finished it is, most alike first.** Genres and
   styles count the same way, as tags. A shared tag counts for how rare it is in
   the collection: sharing Rock, which half a collection has, counts for little,
   and sharing Cool Jazz for a great deal. A tag every record has still counts a
   little, because sharing it is weak evidence rather than none. When the record
   that finished is no longer in the collection, this step separates nothing.

4. **What usually plays at this hour.** The hour is read on the listener's
   clock, as is the hour of every earlier play, so nine in the evening is nine
   in the evening whatever the history files record. Each play is read by the
   offset in force when it played, so a play from before a daylight-saving
   change keeps its hour. Every play in the history within three hours of that
   hour, on any day, is counted by the tags of the record played. A record
   scores the share of those plays its best tag has: if two thirds of what plays
   around nine in the evening is Jazz, a Jazz record scores two thirds. This
   decides little until the history has months in it.

5. **Its rating, best first.** Ratings run 1 to 5. An unrated record counts as
   3.5, between a 3 and a 4, because about half a collection is unrated and
   ranking those last would bury them under every 1-star record.

6. **A shuffle seeded by the date**, for records nothing separates. It holds
   through an evening and moves the next day, so the same record is not named
   every night until the listener gives in and plays it. The date is read on the
   listener's clock, as the hour is, so the shuffle turns at local midnight.

## What it shows and writes

| Where           | What                                                                                                                    |
| --------------- | ----------------------------------------------------------------------------------------------------------------------- |
| The e-ink panel | The record under `NEXT?`, beneath the `LAST` line naming the track that just finished.                                  |
| The webhook     | A `suggestion` object in the playback-ended payload, with the record and the tags it shares with the one that finished. |
| The history     | A `suggestion` line beside the listens, with the record suggested and the record it followed.                           |

The `NEXT?` tag asks rather than announces, because nothing guarantees the
record will go on next. Whether a suggestion was taken shows in the listens
after it rather than in the history line.

## Checking it without a turntable

The same ranking runs over the collection cache and the history directory of an
install, with no record ending to wait for:

```bash
uv run python scripts/suggest.py --after 2825456          # after this release
uv run python scripts/suggest.py --after 2825456 --top 5
uv run python scripts/suggest.py                          # by the history alone
uv run python scripts/suggest.py --seed 2026-08-10        # another evening's shuffle
```

Each row shows the record, the day it last played, how alike it is to the one
named by `--after`, its rating, how well it fits the hour, the tags it shares,
and whether it was suggested lately. A last-played day prefixed with `<` is the
earliest the record could have been played rather than a play the history
recorded. On a young history that is most of them.

`--config`, `--collection` and `--history` point the script at another install,
another collection cache, or another history directory. Durations and works come
from the install's own caches whichever collection cache is read.

## Appendix: in the code

- `now_spinning/suggest.py`: `rank`, the pure ranking over releases and a
  history, reading hours and days in `zone` or by the machine's rules.
  `PlayedInWindow`, `UnplayedInWindow` and `Undated` are the ways a record's
  last play is known. Tag weights are inverse document frequency,
  `log(1 + total / count)`.
- `now_spinning/notify/suggester.py`: `HistorySuggester` runs the ranking on a
  thread and reads the shuffle's day on the listener's clock.
- `now_spinning/notify/endings.py`: `EndingEnricher` attaches the suggestion to
  a settled `RecordEnded`, swallows a suggester that raised, and journals the
  suggestion with what decided it once every answer for the ending is in.
- `now_spinning/notify/history.py`: `HistorySink` writes the `suggestion` line
  from the ending it receives.
- `now_spinning/history/lines.py` and `reader.py`: the `suggestion` line,
  `History.suggested_at`, which the repeat window reads, and `CurrentPlay`, the
  play whose own suggestions it passes over.
- `now_spinning/config.py`: `SuggestConfig`, and the validator that refuses
  `[suggest]` without `[history]`.
- `now_spinning/playback.py`: `SuggestedRelease`, what a sink receives.
- Journal entry kinds: `suggest.suggested`, `suggest.nothing`.
- Tests: `tests/test_suggest.py`, `tests/notify/test_suggester.py`,
  `tests/notify/test_endings.py`.
