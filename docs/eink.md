# The e-ink panel

The panel shows what is playing: the track, the record, the artist, where on the
record you are, what comes next, and how far into the track the playhead is, the
position tracked within the side. When a side ends it shows how the side ended,
what to put on next, and one thing about the record that the sleeve could not
have told you. Between records it changes screen every three hours, between a
year of listening and the suggested record's cover. Turn it on with
`[eink] enabled`. How to pick and wire one is in [hardware](hardware.md). The
events that select what it shows are described in [the webhook](webhook.md), and
the suggestion and the fact in [recommend](recommend.md) and [facts](facts.md).

## The screens

A screen is what should be shown. Every playback event selects one.

**The card** is the now-playing screen. Its header contains the side and the
track number (`SIDE A · TRACK 2`). Below that are the track's title, the artist
and the record. A progress bar with the track's running time fills as the track
plays, where the track has a known duration. The last line, `UP NEXT`, is the
next track on the same side, and reads `End of side` on the side's last track.

**A status** screen is a headline under an icon, with up to three lines under
it.

- *Needle down*: a sleeve icon and a verb such as "Spinning…", chosen at random.
  Shown from the needle drop until music begins.
- *Playing*: shown when music has played for a minute and nothing has identified
  the track. It contains the last identified track, tagged `LAST`, where one
  played earlier in this playback.
- *End of side*: shown when a side plays out. It contains the last track tagged
  `LAST`, the record to put on next tagged `NEXT?` where recommending is on and
  the record ended, and the fact where facts are on.

**The idle screens** are what the panel shows between records, described under
[the idle rotation](#the-idle-rotation).

**Blank** is shown when the idle rotation has nothing to show, and when the
process stops.

A **held** screen keeps whatever the panel shows. A gap between tracks holds the
card, so the panel does not flicker through a status at every track boundary.

### Which event shows which screen

| Event                                  | Screen                                                                                                                                                                   |
| -------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `playback_started`                     | Needle down.                                                                                                                                                             |
| `track_started`                        | Held. Falls back to *Playing* after 60 s unless the track is identified first.                                                                                           |
| `track_identified`                     | The card.                                                                                                                                                                |
| `track_ended`                          | Held. A bar within 5% of its end is drawn full, because the playhead stops where the gap began, seconds short of the track's duration.                                   |
| `track_ended` with `side_ended`        | Held. Falls back to a bare *End of side* after 25 s, though the `playback_ended` behind it, with the fact and the suggestion, arrives sooner when the lookups are quick. |
| `playback_ended`, needle lifted        | The idle rotation, from its first screen.                                                                                                                                |
| `playback_ended`, side or record ended | *End of side*, with the fact and the suggestion.                                                                                                                         |

### Standing screens

An *End of side* stands for 2 minutes, or 3 hours when it ends the record and
contains a suggestion, because acting on it means finding the record. A lift
arriving inside that time leaves it up. Any other screen replaces it at once.
When the time elapses the idle rotation takes over.

```mermaid
stateDiagram-v2
    direction LR
    card --> held: track_ended
    held --> card: track_identified
    held --> end_of_side: playback_ended
    end_of_side --> idle: hold elapsed
    end_of_side --> needle_down: playback_started
    idle --> idle: 3 h elapsed
    idle --> needle_down: playback_started
```

## The idle rotation

Between records the panel moves to the next idle screen every 3 hours, taking
turns.

- **Listening**: a year of days as a grid of cells, a column a week, each shaded
  by the minutes listened that day: none, under 45, under 90, under 180, and
  more. The panel has four grays, so the lightest shade is
  [dithered](https://en.wikipedia.org/wiki/Ordered_dithering) from white and
  light gray. Above the grid are the hours spun, the days with a record on and
  the busiest of them. A history younger than a year is drawn from the day it
  began. It needs `[history] enabled`.
- **Cover**: the suggested record's front cover, dithered into black and white,
  beside its title and artist. It needs `[recommend] enabled` and
  `[musicbrainz] enabled`.

The rotation starts at the cover, while what to put on next is still the
question, and after an end of record at listening, because the end of record
already names the suggestion. A screen with nothing to show is passed over: the
cover with no suggestion or no cover found, listening with no history. Where
every screen is passed over, an end of record is drawn again and anything else
gives way to a blank.

A lift starts the rotation at once. The suggestion stands where it was made
after the record lifted, and is dropped otherwise.

A process that starts with the history on starts the rotation from the history,
with the suggestion written after the last side a record is named for. Its first
screen waits up to 30 seconds for that suggestion's cover to be fetched, so the
panel opens on the cover rather than redrawing for it moments later. A history
with nothing in it leaves the panel as it was.

### The night

A rotation due from `night_start_hour` to `night_end_hour` (local time, 00:00 to
07:00 by default) waits until the end hour, so the panel is not woken for
nobody. An event at night is still drawn. Set both hours the same to rotate
around the clock.

### Covers

A cover is looked up when a suggestion is made, so it is ready by the time the
rotation reaches it, and kept under the cache directory. The pressing's own
cover is asked for first, then its album's, which may be another edition's:

1. The release [MusicBrainz](https://musicbrainz.org) links to the pressing's
   Discogs page, on the [Cover Art Archive](https://coverartarchive.org).
2. The release MusicBrainz files under the pressing's barcode.
3. The album MusicBrainz links to the Discogs master.
4. The album an exact search for the title and artist names.

Discogs's own images are left out: they are photographs of a copy as often as
scans.

A cover kept while the rotation shows something else between records is shown at
once. A record with no cover anywhere is looked up again after
`[musicbrainz] cache_ttl_days`. A lookup that fails, because MusicBrainz or the
archive could not answer, is tried again at the rotation's next move.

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
panel's four gray levels and a full refresh uses the slower 4-gray waveform. The
bar's strip is flattened to black and white so its partial refreshes stay
flash-free.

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
no image to burn in.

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
  which. `card.py`, `status.py`, `listening.py` and `cover.py` draw them, and
  `dither.py` makes the grays the panel lacks. `render.py` turns a screen into a
  frame and its strip.
- `now_spinning/notify/eink/idle.py`: the idle rotation's cycle, what it keeps
  of the playbacks before, the listening tally and the night.
- `now_spinning/collection/covers.py`: the cover cache and the order its sources
  are asked in. `collection/musicbrainz/` is the source.
- `now_spinning/notify/eink/schedule.py`: the refresh decision, the timers
  (grace, idle rotation, bar tick, sleep, anti-burn-in, retry) and their timings
  (`RefreshPolicy`).
- `now_spinning/notify/eink/panel.py`: the hardware. Its comments contain the
  waveform and register reasons, the chip-select parking and the deep clean.
- `now_spinning/notify/eink/selftest.py`: `python -m now_spinning.notify.eink`.
- Config: `EinkConfig` in `now_spinning/config.py`, `[eink]` in
  `now_spinning/templates/config.toml`.
- Journal entry kinds: `eink.painted`, `eink.standing`, `eink.night`,
  `eink.slept`, `cover.found`, `cover.missing`, `eink.unavailable`,
  `eink.unshaped_text`, `eink.render_failed`, `eink.panel_failed`,
  `eink.close_skipped`, `eink.cs_unparkable`.
- Tests: `tests/notify/eink/test_eink.py`, `test_schedule.py`, `test_idle.py`,
  `test_eink_screens.py` and `test_eink_snapshots.py`, the last two against the
  goldens under `examples/*/eink/` and `examples/screens/`.
