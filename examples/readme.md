# Examples: real album sessions as regression examples

Every directory but `screens/` is one recorded album session:

- `data.jsonl` — the session's own journal, distilled: the release's tracklist
  (`collection.release`), the level trace (`levels`), and the truth the journal
  itself cannot hold (`truth.*`). Same format as a live journal, same reader —
  see [journal.md](../docs/journal.md). No audio, so it's safe to commit.
- `expected.json` — the webhook event sequence, identifier call count, and final
  state the pipeline must produce for that session.

`tests/test_examples.py` replays every example through the real process loop,
turntable and album session (the identifier stubbed with the truth, network
lookups disabled) and asserts the output matches `expected.json`.

The replay always uses current `Config()` defaults, never the config recorded on
an example's `process.started`: a threshold change has to show up as an
`expected.json` diff, which is what these examples are for.

## Truth

`truth.track_start` says what was actually playing, and contains a `source`
recording where its time came from:

- `fingerprint` — the identifier named this track and measured how far into it
  the needle was. Time and identity both measured, to a tenth of a second.
- `unlisted` — the identifier fingerprinted the audio but gave a title the
  tracklist doesn't have, which is what a hidden or untitled track looks like.
  The time is the identifier's; the identity comes from the tracklist order.
- `boundary` — the moment music rose out of the gap before it, read off the
  level trace. The time is measured; the identity comes from the tracklist
  order.
- `extrapolated` — a guess, running tracklist durations out from the last placed
  track. Left only where the session measured nothing at all.
- `manual` — someone listened and corrected it.
- `legacy` — carried over from the examples that predate start sources; most
  were hand-corrected, so they count as reviewed.

Everything but `fingerprint` is worth checking, because everything but
`fingerprint` assumes no track was skipped. Re-exporting is safe: a
`fingerprint` start may overwrite anything, but no other source, `unlisted`
included, overwrites a start already marked `manual` or `legacy`.

`truth.identification` records what the identifier answered, one entry per
answer, replayed in order. It contains the confidence the identifier gave, the
`release_title` it named (not always the record on the turntable), a duration
the tracklist lacks, a title that differs from the tracklist, or
`recognized: false` for an ask the identifier recognized nothing in. The album
session adopts that length, and without it the timing model replays disarmed. A
track asked about three times has three of these entries, and a track never
asked about has none. A replay that asks about it anyway gets a confident
identification built from the tracklist, the only invented part of an example.

`truth.noise_floor` is where the floor stood when the session opened this
journal. A journal opens on a needle drop, so the trace holds none of the idle
the floor was adopted from: a replay that starts with no floor adopted stays
without one through the whole first side, and reads that side's groove-quiet
gaps as the needle being lifted. The export takes it from the journal's first
transition. An example written before it was recorded carries none and replays
adopting its own.

A test that needs identification to fail somewhere the session didn't injects
that through a `Scripted` beside the loaded `Example` (`Scripted.unrecognized`,
`Scripted.confidences`). Those are keyed by call number rather than by track,
because they are scripted rather than recorded.

## E-ink goldens

`<example>/eink/` holds a PNG of every screen the panel would show while
replaying that session, in order (`tests/notify/eink/test_eink_snapshots.py`).

`screens/` holds the ones no session produces — identification never landing, a
title too long for the panel, an empty or full progress bar, a missing artist,
the blank screen and the idle rotation's screens
(`tests/notify/eink/test_eink_screens.py`). Add a case there by appending to its
`_SCREENS` list, or to `_idle_screens` for a screen no event selects.

Both are written on first run and compared after that. Regenerate them, and
prune the ones no longer rendered, with:

```bash
UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py tests/notify/eink/test_eink_screens.py
```

Review the diff before committing — it's the only place a layout change is
visible.

## Adding an example

1. Play the record with `[journal] enabled` on. The journal is written to
   `journals/`. A session you only have audio for still works:
   `now-spinning -c config.toml --replay side-a.wav` replays it and writes a
   journal like any other process.

2. Copy the journal off the Pi and run:

   ```bash
   uv run python scripts/export_example.py journals/20260728-193015.jsonl <name>
   ```

3. Review what it prints. Starts marked `REVIEW` are the ones the identifier
   didn't name itself, so their identity rests on no track having been skipped;
   listen, then correct them by editing the `truth.track_start` line's `t` and
   setting its `source` to `manual`.

4. Review `expected.json` — it's what the test asserts, so make sure it matches
   what actually happened in the session.

5. Run `scripts/test tests/test_examples.py` and commit the directory.

After changing turntable, playhead or album session behavior on purpose, re-run
the export against the same journal and review the `expected.json` diff; it
documents exactly how the behavior changed.

The examples recorded before `[musicbrainz]` existed carry, in their
`collection.release` entry, the work facts and learned durations a pass run
after the fact found for their releases, as a session with the section on would
have journaled. Re-exporting one from its original journal would drop them, so
keep the entry when re-exporting, or run the section on and export a new session
instead.
