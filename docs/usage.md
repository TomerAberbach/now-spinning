# Usage

Once Now Spinning is [set up](setup.md), put a record on and it identifies what
is playing.

## The config directory

Everything Now Spinning reads and writes is in one directory, `~/now-spinning`
if you followed the setup:

| Path          | What it holds                                                  |
| ------------- | -------------------------------------------------------------- |
| `config.toml` | Every setting, with a comment on each                          |
| `.env`        | Your ACRCloud and Discogs keys                                 |
| `history/`    | What you have listened to. [Back this up](setup.md#backing-up) |
| `cache/`      | Your collection, and what was learned about it                 |
| `journals/`   | A [log](#the-journal) of each record played                    |

Restart the service after changing a setting:

```bash
sudo systemctl restart now-spinning
```

## Commands

Run these from the config directory, or pass `-c path/to/config.toml`.

| Command                          | What it does                                                                  |
| -------------------------------- | ----------------------------------------------------------------------------- |
| `now-spinning`                   | Listens to the turntable. `-v` shows more detail                              |
| `now-spinning --replay a.wav`    | Listens to a WAV file instead. It writes to your history and webhook as usual |
| `now-spinning web`               | Serves the web app                                                            |
| `now-spinning next-screen`       | Shows the panel's next idle screen now                                        |
| `now-spinning set-screen NAME`   | Shows one [idle screen](#idle-screens) now                                    |
| `now-spinning queue-screen NAME` | Shows one idle screen at the next change. `unqueue-screen` cancels            |
| `now-spinning renew NAME`        | [Fetches data again](#keeping-your-collection-up-to-date)                     |
| `now-spinning durations-report`  | Lists track durations to [fix on Discogs](#fixing-track-durations)            |
| `now-spinning record SECONDS`    | Saves the turntable's audio as a WAV file                                     |
| `now-spinning backup [PATH]`     | Writes a [backup](setup.md#backing-up) to a file or directory                 |
| `now-spinning restore FILE`      | [Restores](setup.md#restoring) a backup                                       |
| `now-spinning watch`             | Prints what is happening now, as JSON. Its fields can change in any release   |

`now-spinning --help` lists the rest, and `now-spinning --version` prints the
version.

## The panel

While a record plays, the panel shows the track, the record, the artist, the
progress through the track, and what comes next. When a side ends, it shows a
fact about the record. When the record ends, it also suggests what to put on
next.

### Idle screens

Between records, the panel shows a new screen every 3 hours, except at night:

| Name          | What it shows                                           |
| ------------- | ------------------------------------------------------- |
| `listening`   | How much you listened on each day of the past year      |
| `distance`    | How much groove the needle has traced                   |
| `trace`       | The loudness of each track on a recently played record  |
| `clock`       | The hours of the day you listen in                      |
| `decades`     | The decades your listening comes from                   |
| `connections` | The people and companies your records share             |
| `collection`  | Every record you own, shaded by how often you played it |
| `genres`      | The genres you listened to, week by week                |
| `most-played` | The records you played most in the last 30 days         |
| `origins`     | Where the last record you played was made               |

A screen without enough data yet is skipped. `[eink]` in `config.toml` sets when
night begins and ends.

### Panel care

Now Spinning sleeps, refreshes, and blanks the panel to follow Waveshare's
advice for avoiding damage. Stop the service before unplugging the Pi, so the
panel is blanked first:

```bash
sudo systemctl stop now-spinning
```

## The web app

The web app shows what is playing, the panel, your history and stats, and your
collection. It also suggests what to put on next. From it you can change the
panel's idle screen and fetch data again.

Anyone on your network can use it without logging in. It refuses requests from
the internet. If you reach it by a name other than the Pi's own, add that name
to `[web] hosts`.

## Keeping your collection up to date

Now Spinning fetches the vinyl in your Discogs collection every 5 hours, because
Discogs forbids showing older data. It also checks for new records when one that
isn't in your collection plays. If you add a record to Discogs within 30 days of
playing it, its name is filled in on the sides already in your history.

After editing a release on Discogs, fetch everything again with
`now-spinning renew collection`. You can also renew:

- `works`: what MusicBrainz lists about your tracks
- `places`: where your records were made

One renewed lately is refused for a while. The web app's **Data** page shows
when each is available again.

### Fixing track durations

Now Spinning measures how long tracks play. `now-spinning durations-report`
lists the tracks whose duration on Discogs is wrong or missing:

```
Miles Davis — Kind Of Blue (2825456)
  A1   So What                          observed   9:22  Discogs   9:04  mismatch
  A2   Freddie Freeloader               observed   9:46  Discogs      —  missing on Discogs
1 release(s), 2 track(s) to fix on Discogs
```

Correct the release on Discogs, then run `now-spinning renew collection`.

## Troubleshooting

Start with the service's output:

```bash
journalctl -u now-spinning -f
```

| Problem                             | What to check                                                                                                                                                                                                                                                    |
| ----------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| The service won't start             | The last line of the output contains the reason, such as a wrong setting or a missing key. Fix it, then start the service again                                                                                                                                  |
| Nothing happens when a record plays | `[audio] device` matches your interface, and the turntable outputs line level. `now-spinning watch` shows the level as `audio.level_dbfs`. If it stays below `[turntable] min_music_dbfs` while music plays, turn up the interface's gain, or lower that setting |
| The output says a key is wrong      | Each key in `.env` is filled in and current. Create a new Discogs token if Discogs refused yours                                                                                                                                                                 |
| A track is never identified         | The output shows whether ACRCloud refused the request, for example over a quota, or didn't recognize the music                                                                                                                                                   |
| A track is identified but not shown | The record is in your Discogs collection, as vinyl. New additions are checked for at most once an hour                                                                                                                                                           |
| The wrong pressing is shown         | Two pressings of a record can sound identical. The mistake is corrected if a later track is on only one of them                                                                                                                                                  |
| The panel stays blank               | `[eink] driver` matches your panel. Paint a test frame, as below                                                                                                                                                                                                 |
| The panel shows a faint old image   | Clean it with `--clear`, as below                                                                                                                                                                                                                                |

To test the panel, stop the service, then from the config directory:

```bash
now-spinning test-panel           # paint a test frame
now-spinning test-panel --clear   # clean a panel with a faint old image
```

### The journal

The journal is a detailed log of each record played, one file per record in
`journals/`. Old files are deleted automatically. When something goes wrong,
attach the file for that record to a
[bug report](https://github.com/TomerAberbach/now-spinning/issues/new).

Bug reports are public, and the file contains your settings. Your keys are left
out, but search the file for these and remove them first:

- your location (`home`)
- your webhook's URL, which is repeated in any line about a failed request
- the Discogs usernames and `[web] hosts` you set
- folder names that contain your name

Turning the journal off also turns off `record` and the `trace` screen.
