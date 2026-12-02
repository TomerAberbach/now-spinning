# The e-ink panel

The panel shows what is playing: the track, the record, the artist, where on the
record you are, what comes next, and how far into the track the playhead is, the
position tracked within the side. When a side ends it shows how the side ended,
what to put on next, and one thing about the record that the sleeve could not
have told you. Between records it changes screen every three hours, between a
year of listening, how much groove the needle has traced, and where the last
record played was made. Turn it on with `[eink] enabled`. How to pick and wire
one is in [hardware](hardware.md). The events that select what it shows are
described in [the webhook](webhook.md), and the suggestion and the fact in
[suggestions](suggestions.md) and [facts](facts.md).

## The screens

A screen is what should be shown. Every playback event selects one.

**The card** is the now-playing screen. Its header contains the side and the
track number (`SIDE A · TRACK 2`). Below that are the track's title, the artist
and the record. A progress bar with the track's running time fills as the track
plays, where the track has a known duration. The last line, `UP NEXT`, is the
next track on the same side. It reads `End of side` on the side's last track,
and `End of record` on the record's.

**A status** screen is a headline under an icon, with up to three lines under
it.

- *Needle down*: a sleeve icon and a verb such as "Spinning…", chosen at random.
  Shown from the needle drop until music begins.
- *Playing*: shown when music has played for a minute and nothing has identified
  the track. It contains the last identified track, tagged `LAST`, where one
  played earlier in this playback.
- *End of side*: shown when a side plays out. It contains the last track tagged
  `LAST`, and the fact where facts are on.
- *End of record*: shown when a record ends. It contains what *End of side*
  does, and the record to put on next tagged `NEXT?` where suggestions are on.

**The idle screens** are what the panel shows between records, described under
[the idle rotation](#the-idle-rotation).

**Blank** is shown when the idle rotation has nothing to show, and when the
process stops.

A **held** screen keeps whatever the panel shows. A gap between tracks holds the
card, so the panel does not flicker through a status at every track boundary.

### Which event shows which screen

| Event                           | Screen                                                                                                                                                                                                            |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `playback_started`              | Needle down.                                                                                                                                                                                                      |
| `track_started`                 | Held. Falls back to *Playing* after 60 s unless the track is identified first.                                                                                                                                    |
| `track_identified`              | The card.                                                                                                                                                                                                         |
| `track_ended`                   | Held. A bar within 5% of its end is painted full, because the playhead stops where the gap began, seconds short of the track's duration.                                                                          |
| `track_ended` with `side_ended` | Held. Falls back to a bare *End of side*, or *End of record* with `record_ended`, after 25 s, though the `playback_ended` behind it, with the fact and the suggestion, arrives sooner when the lookups are quick. |
| `playback_ended`, needle lifted | The idle rotation, back where the record interrupted it.                                                                                                                                                          |
| `playback_ended`, side ended    | *End of side*, with the fact.                                                                                                                                                                                     |
| `playback_ended`, record ended  | *End of record*, with the fact and the suggestion.                                                                                                                                                                |

### Standing screens

An *End of side* or *End of record* stands for 2 minutes, or 3 hours when it
contains a suggestion, because acting on it means finding the record. A lift
arriving inside that time leaves it up. Any other screen replaces it at once.
When the time elapses the idle rotation takes over.

```mermaid
stateDiagram-v2
    direction LR
    card --> held: track_ended
    held --> card: track_identified
    held --> end_of_side: playback_ended, side ended
    held --> end_of_record: playback_ended, record ended
    end_of_side --> idle: standing elapsed
    end_of_side --> needle_down: playback_started
    end_of_record --> idle: standing elapsed
    end_of_record --> needle_down: playback_started
    idle --> idle: 3 h elapsed
    idle --> needle_down: playback_started
```

## The idle rotation

Between records the panel moves to the next idle screen every 3 hours, taking
turns. A record put on interrupts the rotation, and the rotation returns to
where it left off once the record's screens give way. A screen that stood at
least half its 3 hours counts as seen, so the rotation goes on with the screen
after it. A screen cut shorter is shown again where it has four items to show.
The process keeps this in memory, so the rotation starts from its first screen
after a restart.

- **Listening**: a year of days as a grid of cells, a column a week, each shaded
  by the minutes listened that day: none, under 45, under 90, under 180, and
  more. The panel has four grays, so the lightest shade is
  [dithered](https://en.wikipedia.org/wiki/Ordered_dithering) from white and
  light gray. Above the grid are the hours listened, the days with a record on
  and the busiest of them. A history younger than a year is drawn from the day
  it began. It needs `[history] enabled`.
- **Distance**: the record icon above how much groove the needle has traced
  since the history began, in the `units` the config sets, and how many turns
  the platter made. Where `[home]` is set, a city the distance would reach from
  home is named with it: the most populous city at least half as far and no
  farther, or short of one the farthest city within the distance, passing over
  the one home is in. It needs `[history] enabled`.

The distance is worked back from how long each side played, from the needle drop
to idle, so the gaps and the run-out count. A side turns at the speed Discogs
lists for its record, and otherwise at 45 rpm for a 7" and 33⅓ for the rest. The
needle averages the middle of the grooved area, taking every side to fill its
record from the lead-in to the innermost groove the standard allows, and a
record whose size Discogs leaves out is taken for a 12". An hour of an LP is
2,000 turns and about 0.8 miles. The cities are those of 100,000 people or more,
from [GeoNames](https://www.geonames.org) under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

- **Trace**: the tracks of the record heard most fully as lines stacked down the
  panel, each rising with its level and hiding the lines above it, after Harold
  D. Craft Jr.'s plot of the pulsar CP 1919 that became the cover of Joy
  Division's *Unknown Pleasures*. The record is whichever of the last ten
  journals heard the largest share of its tracklist, the newest where two heard
  as much, among those that heard four tracks if any did, so a record cued for a
  minute leaves the last one played through on the screen. Every track of the
  sides heard has a line, in tracklist order, and the playhead places each
  stretch of playing in the tracklist. A stretch is cut where the playhead moved
  to the next track with no gap, and a track heard either side of a quiet
  passage is one line. Each line is drawn from the journal's level trace, a
  second at a time and smoothed over seven. The levels are scaled to the
  record's own, so a quiet record rises as far as a loud one, and the silence at
  either end of a track is left off. A track heard from within 20 seconds of its
  start to within 20 seconds of its end, or of no known duration, spans the
  width whatever its length, so the lines stack as a block. Otherwise the line
  is placed on the scale of the track's duration: it rises where the needle was
  dropped into the track and falls where it was lifted, flat either side. A
  track not heard for 30 seconds is a flat line. It needs `[journal] enabled`
  with its level trace, and has nothing to show where none of the last ten
  journals holds a track heard.

- **Clock**: a clock face whose hours are shaded by the minutes listened in them
  over the listening screen's year, the morning hours on the inner ring and the
  afternoon and evening hours on the outer. A listen that runs past the hour
  counts toward each hour it ran through. Each hour is shaded against the
  busiest, so the face shows the shape of a day whatever the total. The heading
  names the part of the day listened in most: the morning from 5 am, the
  afternoon from noon, the evening from 5 pm and the night from 9 pm into the
  small hours. The subheading names the busiest hour, and the hands show the
  minute of it a record was playing at most often, each minute taken with the
  five either side of it so one long sitting does not set it alone.

- **Decades**: a bar for each decade, its height the time listened to records
  that first came out in it, over the listening screen's year. The year is the
  master's first release that Discogs lists, so a reissue counts toward the
  decade the music came from. The heading names the decade heard most and the
  subheading the year. A record Discogs leaves undated is left out, and the
  screen has nothing to show while the listens of dated records in the year come
  to less than a minute in every decade.

- **Connections**: the records along a line, by the year each first came out,
  and an arc from each record a name is credited on to the next one along the
  line it is credited on, after Martin Wattenberg's *The Shape of Song*, whose
  arcs join each passage of a piece to the next place it repeats. A name is a
  person in a track's personnel or a company that did a stage of the record's
  making. An arc is thicker for more names shared, and the arcs of the name
  credited on the most records are black. Discogs gives personnel no ID, so two
  people of one name are taken for one. It has nothing to show where no two
  records share a name.

- **Collection**: every record in the collection as a cell, shaded by how many
  times it was played over the listening screen's year: none, once, twice, three
  or four times, and more. The most played come first, so the grid runs from
  dark to empty and shows how much of the collection is played. The heading
  counts the records played, and the subheading names the one played most where
  one was played more than once. The cells grow to fill the panel, so a small
  collection is drawn as large cells and a large one as small ones. The shades
  of the played records are dithered from black and white alone, because the
  panel's own grays settle into grain over a large cell.

- **Genres**: the time listened to each genre week by week over the listening
  screen's year, as bands stacked about a middle line that swell where a genre
  was listened to more, after Lee Byron's streamgraph of his own Last.fm
  listening and the centered baseline of ThemeRiver. The five genres listened to
  most are bands of their own, the most in the middle, and the rest one band. A
  record Discogs files under several genres is shared among them. Each band is
  named on a white label where it has the most room for one, because black type
  is hard to read on the light gray the panel drives. A band too thin for its
  label goes unnamed. The heading counts the weeks the genre listened to most
  led. The screen needs three weeks of history.

- **Most played**: the records played most in the last 30 days, up to five, each
  with its rank, title, artist and plays as a bar. A record played as often as
  another ranks ahead of it where it was played more recently. The subheading
  counts the records played in those days and their plays. It has nothing to
  show while nothing has been played in them.

- **Origins**: where the record played last was made, as points on a map of the
  land around them, with home marked by a house where `[home]` is set. Each
  point is a company the record credits with a stage of its making, labelled
  with its stages, and the companies are named under the map: "Recorded at Van
  Gelder Studio · Pressed at United Record Pressing". A stage is a role Discogs
  credits a company with: recorded or overdubbed at, mixed or edited at,
  mastered or remastered at, lacquer cut at, plated at, pressed by, and a sleeve
  printed by. A role such as a copyright or a distributor names an office, and
  is left out. Only the stages the record credits and that could be placed are
  shown, so the screen claims nothing about the rest. The map fits the points
  and home, spanning at least 25 degrees and across the Pacific where that is
  narrower. A label that has no room beside its point is left to the caption,
  and where a long title and caption leave too little room, the map is left out.

  A company is placed as a fact's plant is (see [facts](facts.md)), and kept in
  the cache. The screen is built from the places already known: the most
  recently played record with one is shown, and the companies the recent records
  name that are not yet placed are looked up meanwhile, so they appear at the
  next move. It needs `[history] enabled`. The land and the borders are
  [Natural Earth](https://www.naturalearthdata.com)'s, in the public domain.

A screen with nothing to show is passed over, as listening is with no history,
and so is one with fewer than four items to show: days with a record on, tracks
heard, hours or decades listened to, arcs, records played, genre bands or ranked
records. The distance and origins screens are shown however little they hold,
because a distance is one number and few records credit four companies. Where
every screen is passed over, an end of record with a suggestion is painted again
and anything else gives way to a blank.

A screen that cannot be built or rendered is passed over too, and the journal
records it once until the screen is drawn again. Where that leaves no screen to
show, the rotation tries again 3 hours later. A refresh the panel fails is
retried after a minute, as is a move made while the history cannot be read.

A lift starts the rotation at once, and so does a process that starts with the
history on. `now-spinning next-screen` moves it on at once, even at night, and
`now-spinning set-screen NAME` shows the screen of that slot, such as `origins`
or `most_played`, and the rotation goes on from it. It shows a screen of fewer
than four items too. Both commands are refused while a record is playing or
where the history is off. A screen with nothing to show is refused too, and the
panel stays as it was.

`now-spinning queue-screen NAME` queues a screen for the rotation's next move,
ahead of the rotation's own order and even while a record is playing. One screen
is queued at a time, so queueing another replaces it, and
`now-spinning unqueue-screen` drops it. A queued screen that has nothing to show
or cannot be drawn when its turn comes is dropped, as is one the panel fails to
paint, and a restart drops it too. Queueing is refused where the history is off.

### The night

A rotation due from `night_start_hour` to `night_end_hour` (local time, 00:00 to
07:00 by default) waits until the end hour, so the panel is not woken for
nobody. An event at night is still painted. Set both hours the same to rotate
around the clock.

## Refreshes

A refresh is one drive of the panel. A full refresh paints the whole panel,
flashing it through black and white first. A partial refresh paints a strip of
rows without the flash. Each screen arriving gets one of the following.

- **Skipped** when it is identical to what the panel shows, to the pixel the
  progress bar fills.
- **Partial** when the progress bar alone has grown, the panel is awake, and
  fewer than 20 partial refreshes have run since the last full one. Waveshare's
  manual forbids partial refreshes without end, so the twenty-first is full.
- **Full** otherwise.

A strip is full-width and black and white only. With `grayscale` on, text is
[antialiased](https://en.wikipedia.org/wiki/Spatial_anti-aliasing) into the
panel's four shades and a full refresh uses the slower 4-gray waveform. Where
much of a frame is gray, that waveform leaves black looking gray, so a partial
refresh follows it and drives the black pixels alone to black again. A frame
more than a twentieth gray is cleared through black before it is painted,
because a single clear leaves a trace of the frame before that a large gray
shows. A card's antialiased type stays under that, so a track change is not
cleared through black. The bar's strip is flattened to black and white so its
partial refreshes stay flash-free.

### The progress bar

The bar advances by partial refreshes, one at least `min_progress_refresh_s`
apart. A long track ticks more slowly than that, so the rest of the track fits
the partial refreshes left before a full one would flash mid-track, with one
held back to paint the bar full at the track's end. A tick never waits past the
3 minutes after which the panel sleeps, because a tick on a sleeping panel is a
full refresh. Set it to 0 to switch the bar's advance off. The card still shows
where the track was when it was identified.

Every refresh counts toward the panel's rated life of about a million. Keep the
setting between 15 and 30 s, and avoid a value such as 3 s on an always-on
build.

## Sleep and burn-in

The panel sleeps after 3 minutes without a paint, because Waveshare's manual
warns that a panel held powered between refreshes is left in a high voltage
state that damages it. The frame stays visible asleep, and the next refresh is
full because sleep loses the base frame a partial refresh works from. Three
minutes outlasts a gap between tracks and a side flip, so an ordinary side wakes
the panel once.

While asleep with a frame up, the panel is painted again every 12 hours against
burn-in, because the manual requires a refresh at least every 24 hours. The idle
rotation paints sooner, so this applies to a screen it leaves alone. The paint
wakes the panel, and 3 minutes later it sleeps again. A blank is never painted
again: white is what the manual says to leave an unused panel on, and it holds
no frame to burn in.

```mermaid
stateDiagram-v2
    direction LR
    awake --> asleep: unpainted for 3 min
    asleep --> awake: a screen arrives, painted by a full refresh
    asleep --> awake: 12 h with a frame up, painted again
```

Sleep cuts the panel's supply, but the Pi's
[SPI](https://en.wikipedia.org/wiki/Serial_Peripheral_Interface) driver leaves
the [chip select](https://en.wikipedia.org/wiki/Chip_select) pin driven high.
That back-feeds the unpowered controller through the pin's protection diode, and
the panel drifts to a mottled gray over the following minutes. Whenever the
panel sleeps, the pin is driven low with `pinctrl`, or `raspi-gpio` on older
Raspberry Pi OS. Both ship with the OS. Without either the panel still works,
grays while idle, and is cleaned by the next refresh. A refresh whose pin cannot
be handed back to the SPI driver fails with the panel unpowered, and is retried.

A paint that fails may leave the panel powered, so it sleeps 3 minutes after the
failure even when it was asleep before.

On shutdown a panel showing a frame is painted blank and put to sleep, because
the manual asks for a cleared screen before storage. A panel already blank is
only put to sleep. A panel that cannot be opened at start, because the driver is
missing or nothing is wired, is left off, and the rest of the process runs
unaffected.

## The self-test

Paint a test frame to check the wiring and the driver without a record. On the
Pi, run it with the Python the service is installed under:

```bash
panel=~/.local/share/uv/tools/now-spinning/bin/python
$panel -m now_spinning.notify.eink                      # the driver in config.toml
$panel -m now_spinning.notify.eink --driver epd13in3k   # try another driver
$panel -m now_spinning.notify.eink --gray               # a four-step gray ramp
$panel -m now_spinning.notify.eink --clear              # deep-clean a ghosted panel
```

It prints the panel's size and paints the frame, or reports why the panel failed
to open. The frame stays up until something else paints. `--gray` paints a ramp
labelled 0 to 3 that must darken to the right in four steps. `--clear` flushes
the panel through eight black-and-white cycles, for a ghosted panel. Ghosting is
a faint retained frame, and is recoverable unless sunlight has damaged the film.
`-c` selects a config file other than the one in the working directory.

## Appendix: in the code

- `now_spinning/notify/eink/sink.py`: the event sink, its worker task and the
  turn that picks the next screen or the due timer.
- `now_spinning/notify/eink/screen.py`: the screen types and which event selects
  which. `screens/` draws each of them, one module a screen, and `render.py`
  turns a screen into a frame and its strip. The idle rotation's cycle of slots
  is in `now_spinning/idle_slot.py`.
- `now_spinning/notify/eink/draw/`: what the screens are drawn with. `text.py`
  places type, `sheets.py` holds the grays a screen fills, dithered by
  `dither.py`, and the fine lines it draws larger and shrinks, `cells.py` holds
  the cells and the legend the grids share, and `typeset.py` shapes the type.
- `now_spinning/notify/eink/idle.py`: the idle screens' data and text, and the
  night.
- `now_spinning/stats/`: what the idle screens count, each in a module of its
  own, over any range of days. The headings are worded in `idle.py`
- `now_spinning/stats/groove.py`: the groove traced, worked back from each
  playback. `cities.py` names a city as far, from `cities.json`, which
  `scripts/cities.py` copies from GeoNames.
- `now_spinning/notify/eink/screens/origins.py`: the origins screen's map, its
  projection and its labels. `land.py` reads `land.json`, which
  `scripts/land.py` copies from Natural Earth. The stages and the roles they
  come from are in `now_spinning/stats/origins.py`, and the companies are placed
  by `collection/places.py`'s `PlaceLocator`, which the facts share.
- `now_spinning/notify/eink/schedule.py`: the refresh decision, the timers
  (grace, idle rotation, bar tick, sleep, anti-burn-in, retry), their timings
  (`RefreshPolicy`), and the idle screen a record interrupted (`Interrupted`).
- `now_spinning/notify/eink/panel.py`: the hardware. Its comments contain the
  waveform and register reasons, the chip-select parking and the deep clean.
- `now_spinning/notify/eink/selftest.py`: `python -m now_spinning.notify.eink`.
- Config: `EinkConfig` in `now_spinning/config.py`, `[eink]` in
  `now_spinning/templates/config.toml`.
- Journal entry kinds: `eink.painted`, `eink.standing`, `eink.night`,
  `eink.queued`, `eink.unqueued`, `eink.slept`, `eink.unavailable`,
  `eink.unshaped_text`, `eink.render_failed`, `eink.panel_failed`,
  `eink.close_skipped`, `eink.cs_unparkable`.
- Tests: `tests/notify/eink/test_eink.py`, `test_schedule.py`, `test_idle.py`,
  `test_eink_screens.py` and `test_eink_snapshots.py`, the last two against the
  goldens under `examples/*/eink/` and `examples/screens/`.
