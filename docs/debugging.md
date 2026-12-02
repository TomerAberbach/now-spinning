# Debugging a session

When a record played and the wrong thing was shown, identified or written down,
the [journal](journal.md) of that record holds the answer.

## Which tool answers which question

```mermaid
flowchart TD
    Q[What went wrong?] --> D[What the pipeline decided]
    Q --> M[Whether the right record was found]
    Q --> A[How the audio was measured]
    D --> J["scripts/journal"]
    M --> R["scripts/refind.py and scripts/discogs"]
    Q --> C[Why a clip failed]
    A --> W["record, then --replay"]
    C --> S["scripts/resend_clips.py"]
```

The journal records every decision and reconstructs everything but the audio. A
question about the measurement itself requires a
[WAV](https://en.wikipedia.org/wiki/WAV) recorded alongside. A question about
what the identifier was given requires one too, or a
[saved clip](identification.md#saved-clips) where `[clips]` is on.

## Reading a journal

`scripts/journal` prints a journal as a timeline. With no argument it copies the
newest journal from the Pi and prints which one it took:

```bash
scripts/journal                        # the newest journal on the Pi
scripts/journal --list                 # every journal on the Pi, newest first
scripts/journal <name>                 # one journal on the Pi, by file name
scripts/journal path/to/local.jsonl    # a file on this machine
scripts/journal --save copy.jsonl      # keep the copy, and print it
```

Use `--save` when a later step requires the file, because the journal on the Pi
is still being written and two copies can differ. The default Pi is
`pi@now-spinning.local`, and `NOW_SPINNING_PI` in the environment overrides it.

Each line of the timeline is one entry: its `t`, its kind, and its fields. Flags
shape the timeline:

| Flag              | Effect                                                                        |
| ----------------- | ----------------------------------------------------------------------------- |
| `--levels`        | Keep the level trace, which is hidden by default because it is most of a file |
| `--from T --to T` | Show only entries between two moments on the time base, in seconds            |
| `--raw`           | Print every field, including the config and the identifier's raw body         |

Two kinds are expanded under their line. An `identify.returned` shows every
identification the identifier ranked, with its confidence, duration and offset,
so a reading from a lower-ranked identification is visible. A
`collection.release` shows the tracklist in force, with each track's duration
and credits.

### Walking a session

Read the whole journal before forming a view, then re-read a window with
`--from` and `--to`. Build the sequence in this order: the transitions, what was
identified and accepted, where the playhead went, and what reached the sinks.

- **Transitions.** A `turntable.transitioned` entry contains the rule that
  concluded it. More than one rule concludes a gap and more than one ends a
  side, so the states alone leave open which rule fired. Re-read a transition
  whose rule fired on a level that was still music, or on quiet blocks too few
  to mean anything, with `--levels`.
- **Identification.** Every identify call ends in exactly one outcome entry, and
  that entry records why the answer stood or fell. Count `identify.request`
  against `identify.accepted` to find calls spent on a track already identified,
  or attempts after the answer was already right.
- **The playhead.** The playhead is the tracked position within the side. A
  `playhead.overrun` means the gap rules missed a boundary and the overrun check
  caught it, at the cost of an identify call and a late track start. One or two
  in a side are ordinary. An overrun on most of a side's tracks means gap
  detection failed on that pressing.
- **Durations.** A `duration.discarded` records why a track span, one track's
  timed playback, was discarded instead of becoming an observed duration. A
  boundary with neither that entry nor `duration.observed` had no span open, and
  durations that never accumulate leave the timing model disarmed on the next
  playback.
- **The sinks.** `event.dispatched` and its siblings are what left the process.
  They can differ from what the turntable concluded, because a gap or run-out is
  held until what follows settles it.

A journal records what the pipeline concluded, never what was on the platter.
Knowing what played, and what the panel or webhook showed at the time, turns a
guess into a check.

## Re-running the find

`scripts/refind.py` takes a journal and re-runs the find and acceptance over
every identification it recorded, as the code stands now, and so separates a bug
that is still live from one already fixed:

```bash
uv run python scripts/refind.py copy.jsonl
uv run python scripts/refind.py copy.jsonl --collection cache.json --config config.toml
```

It prints one line per `identify.returned` entry: the moment, the top
identification's confidence and title, and the acceptance, `ACCEPTED`, `HELD`
for an identification not in the collection, or `REJECTED`, with the readings
the collection found.

The releases come from the collection cache, with the tracklists the journal
itself holds added, so a record no longer in the collection still replays. The
observed durations are laid over them, and what was learned from MusicBrainz is
where `[musicbrainz]` is on, both from the config's cache directory. Each
identification is judged against the playhead the journal had seeded before it,
which is what constrains a weak acceptance. With no `--config` the defaults
apply, and with no `--collection` the cache is read from the default cache
directory.

## Resending a clip

With `[clips]` on, the clip of a failed attempt is saved, and
`identify.clip_saved` holds its file name. `scripts/resend_clips.py` sends it to
the identifier again as it was, each channel alone, and from later starts. Run
it from a directory with a `config.toml` and the `.env` that holds the keys, or
name the config:

```bash
uv run python scripts/resend_clips.py clips/<name>.wav
uv run python scripts/resend_clips.py clips/<name>.wav --config other/config.toml
```

It prints what each variation is identified as. Every variation is a real call,
about six for each clip, and the identifier can answer the same clip
differently.

## What Discogs serves

`scripts/discogs` prints what the Discogs API serves for a release, as the
program reads it: the credit, the title, the format, and the tracklist with each
track's position, duration and credits. It shows whether the tracklist or the
find was at fault.

```bash
scripts/discogs <release-id>           # the tracklist, as parsed
scripts/discogs <release-id> --raw     # the whole JSON body
```

The release id is `release_id` on `identify.accepted` or `playhead.seeded`. The
token is `DISCOGS_TOKEN`, read from the first of these that has it:

1. The environment
2. The `.env` in the current directory
3. The `.env` on the Pi

## Watching the live state

`now-spinning watch` prints what the running process is doing now, a line of
JSON at each change, until it is interrupted:

```
{"audio": {"turntable": "playing", "level_dbfs": -24.1, ...}, "playing": {"kind": "track", ...}}
```

The level and the floor are the last ones journaled, about a second old while a
record plays and up to a minute old while the turntable is idle. With
`[journal] levels` off they change only when the turntable's state does. The
`identify` is null before a playback's first one, then one of:

| Value               | Meaning                                               |
| ------------------- | ----------------------------------------------------- |
| `asking`            | A clip is with the identifier                         |
| `accepted`          | The answer stands                                     |
| `rejected`          | An answer came back and did not stand                 |
| `not_in_collection` | The identification is of no release in the collection |
| `unrecognized`      | The identifier recognized nothing                     |
| `refused`           | The identifier refused the request                    |
| `no_answer`         | The call was cancelled, failed or went unanswered     |
| `gave_up`           | No ordinary attempts are left                         |

`not_in_collection` holds the artist and title of the last answer, where it is
of no release in the collection, and keeps them when the attempts run out after
it.

`playing` is what the [playback events](webhook.md) add up to, by its `kind`:

| `kind`           | Meaning                                                                 |
| ---------------- | ----------------------------------------------------------------------- |
| `nothing`        | No playback, or one ended by a lift                                     |
| `unidentified`   | A playback whose track nothing has named                                |
| `track`          | A track, with when it began                                             |
| `between_tracks` | A track ended, with `side_ended`                                        |
| `side_ended`     | A side ended, with its fact and its suggestion, until the next playback |
| `record_ended`   | A record ended, likewise                                                |

The events are held until what follows proves them, so `playing` trails `audio`.
A gap reads as `track` until the next track is known, and `playing` waits up to
30 seconds behind an ending while its fact is looked up. `audio`'s `turntable`
is current throughout.

`panel` is null without a panel. Otherwise it holds what the panel shows and
when that was painted, what a full refresh under way paints, whether the last
paint failed, the queued slot, the slot the rotation's own order goes to next,
and when its next move is due. A slot with nothing to show is passed over when
its turn comes.

`renewals` holds each cache that can be renewed. `running` is how many releases,
titles or companies of how many the renewal under way has gone through, and null
where none is. `last` is when the last finished and why it failed.
`available_at` is when the next is taken. A fetch of the collection reports no
total.

The line is repeated every 10 seconds where nothing changes.

## Replaying the audio

A question about how levels were measured, or about what the identifier was
given, requires the audio. Ask the running service for a recording, and copy it
and its journal to your computer when it is saved:

```bash
scripts/record-on-pi 600                 # ten minutes, into recordings/
```

Nothing restarts, so the record playing carries on being tracked. Recording is
opt-in because a 20-minute side is about 210 MB, and one recording lasts up to
an hour. On the Pi itself, `now-spinning record 600` asks for one and prints the
WAV's path once it is saved.

The journal copied with the recording includes the entries held at a needle
drop, when that journal is still open. Those entries may later move to the next
journal, which names this one as `previous`. On the Pi, `now-spinning snapshot`
prints the open journal with its held entries.

A recording is a companion of the journal. It is saved beside the journal open
when it starts, under the same name with `.wav` in place of `.jsonl`, and
renamed whenever that journal is renamed. While it runs it also follows the
process into a new journal, so a recording that began while idle and ran into a
different record is named after that record, and its new journal records where
its first sample falls. A second recording in one journal adds a number, as in
`<journal>.2.wav`, and pruning a journal deletes its recordings. With
`[journal] enabled` off, recording is refused, as is a second recording while
one runs.

Replay a recording through the whole pipeline with no hardware:

```bash
now-spinning -v --replay recordings/<journal>.wav
now-spinning -v --replay recordings/<journal>.wav --loop   # start again when the file ends
```

A replay is a process like any other. It requires a config directory, reads the
collection from the cache, calls the identifier, and writes a journal of its
own. With `-v` the terminal shows a level and floor line every second, which is
what to compare against the `[turntable]` bounds when transitions fire at the
wrong time.

To replay with the Pi's secrets and collection and no install of your own,
replay on the Pi:

```bash
scripts/replay-on-pi recordings/<journal>.wav
```

It replays in a directory of its own beside the live install, with the live
config's sinks turned off, Discogs fetching off and copies of the live caches,
so the service carries on undisturbed. It runs as long as the recording, spends
real identify attempts, and ends by printing the journals it wrote, for
`scripts/journal` to read. Each run empties the replay's journals directory
first, and stopping the script stops the replay. It runs the code on the Pi, so
deploy a change before replaying it.

The WAV's first sample is not `t=0` on the journal's time base, because a
recording starts partway through the process. The `wav.first_block` entry
records the offset, so align on it when cutting audio out at an entry's `t`.

## Examples

An example is a real album session committed under `examples/<name>/`, replayed
by the tests. It holds:

- `data.jsonl` is the session's journal, distilled to the tracklist, the level
  trace, and truth entries, which record what was playing: which track started
  when, what the identifier answered, and where the
  [noise floor](https://en.wikipedia.org/wiki/Noise_floor) stood. It holds no
  audio.
- `expected.json` is what the pipeline must produce for that session: the events
  the sinks received, the number of identifier calls, and the final state.

The test replays every example through the real loop, with the identifier
answered from the truth entries and the network off, and compares the output
with `expected.json`. The replay uses the current default settings rather than
the config its process ran with, so a threshold change shows up as a diff in
`expected.json`.

```bash
scripts/test tests/test_examples.py
```

### Turning a journal into an example

```bash
uv run python scripts/export_example.py copy.jsonl [name]
```

With no name, the release's title is used. The export reads the journal, derives
where each track started, and writes `data.jsonl` and `expected.json`. It
refuses a journal with no level trace, one where nothing was identified, and one
in which more than one record played.

A journal cannot supply the truth by itself, because it records what the
pipeline concluded, and a track the pipeline missed leaves nothing to recover it
from. So each track start is printed with how it was derived, and the ones
marked `REVIEW` rest on no track having been skipped:

| Start source   | How the start was found                                                    | Check    |
| -------------- | -------------------------------------------------------------------------- | -------- |
| `fingerprint`  | The identifier named the track and measured how far into it the needle was | Nothing  |
| `unlisted`     | The identifier measured the time under a title the tracklist lacks         | Identity |
| `boundary`     | Music rose out of the gap before it, read off the level trace              | Identity |
| `extrapolated` | Durations run out from the last placed track                               | Both     |
| `manual`       | Someone listened and corrected it                                          | Nothing  |
| `legacy`       | From an example written before start sources were recorded                 | Nothing  |

Correct a start by editing the `t` on its `truth.track_start` line and setting
its `source` to `manual`. A track printed as `NOT PLACED` has no start at all,
so write the line by hand. Re-exporting is safe: a
[fingerprint](https://en.wikipedia.org/wiki/Acoustic_fingerprint) may overwrite
anything, and no other source overwrites a start marked `manual` or `legacy`.
Re-run the export after correcting, because `expected.json` is derived from the
starts as they stood.

Then review `expected.json` against what happened. An example is a committed
assertion that the behavior it records is correct, so a session with a mistake
in it becomes a test that requires the mistake.

A new example also requires the panel goldens, one PNG per screen the panel
would show during the session. Generate them, look at each one, and commit them:

```bash
UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py
```

The truth entries are specified in [examples/readme.md](../examples/readme.md).

## Appendix: in the code

- `scripts/journal` fetches and prints. `scripts/read_journal.py` formats the
  timeline, and `scripts/pi-env` holds the Pi's host and paths.
- `scripts/refind.py` runs `analyze.resolve.best_resolution` and
  `analyze.acceptance.accept` over `identify.returned` entries, laying what was
  learned about the works over the tracklists the way the process does.
- `scripts/resend_clips.py` builds each variation with `audio.clips.build_clip`
  and reads a clip with `audio.failed_clips.read_failed_clip`.
- `scripts/discogs` calls the Discogs API directly.
- `scripts/export_example.py` and `now_spinning/example/export.py` derive an
  example. `example/__init__.py` holds the `truth.*` kinds and `StartSource`,
  and `example/replay.py` runs the pipeline over one.
- `now_spinning/args.py` parses `--replay`, `--loop`, `-v`, `-c`, `record` and
  `snapshot`.
- `scripts/record-on-pi` sends `record` over SSH, copies the files back, and
  replaces the journal with `snapshot`'s copy while that journal is open.
  `now_spinning/control.py` takes both requests on the `control_socket`
  setting's Unix socket, `audio/recorder.py` starts and stops the recording,
  `journal/segments.py`'s `Recording` names it after the open journal, and
  `journal/writer.py`'s `JournalFile.snapshot` appends the held entries to the
  written ones.
- `tests/test_examples.py` replays every example, and
  `tests/notify/eink/test_eink_snapshots.py` writes and compares the goldens.
- `scripts/replay-on-pi` builds the replay's install on the Pi, and
  `scripts/pi-env` holds where.
- `.claude/skills/audit-journal` and `export-example` are the journal workflows,
  and `audit-recording` compares a replay with the journal it was recorded
  beside, as Claude Code skills.
