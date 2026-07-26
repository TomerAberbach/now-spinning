# Examples: real-session regression fixtures

Every directory but `screens/` is one recorded listening session, reduced to
derived data (no audio, so safe to commit):

- `data.json` — per-100ms RMS level trace, the release's Discogs tracklist,
  and the ground-truth track start times (what was actually playing when).
- `expected.json` — the webhook event sequence, ACR call count, and final
  state the pipeline must produce for that session.

`tests/test_examples.py` replays every example through the real
orchestrator/state machine/tracker (ACR stubbed with the ground truth,
network lookups disabled) and asserts the output matches `expected.json`.

`data.json` can also script ACR's imperfections, to regression-test the
recovery paths (all optional):

- `acr_no_match` — 1-based identify-call numbers that return no match
- `acr_scores` — per-call score overrides (e.g. `{"2": 49}`)
- `acr_durations` — recording length by position, what real ACR reports;
  required when the Discogs tracklist has no durations, since the tracker
  adopts ACR's duration then (see `examples/marbled/`)
- `acr_titles` — reported title by position, when ACR's metadata differs
  from the Discogs tracklist (e.g. dropping an "(Intro)" qualifier — see
  `examples/submarine/`)

## E-ink goldens

`<session>/eink/` holds a PNG of every screen the panel would show while
replaying that session, in order (`tests/test_eink_snapshots.py`).

`screens/` holds the ones no session produces — identification never landing,
a title too long for the panel, an empty or full progress bar, a missing
artist, the blank resting screens (`tests/test_eink_screens.py`). Add a case
there by appending to its `_SCREENS` list.

Both are written on first run and compared after that. Regenerate them, and
prune the ones no longer rendered, with:

```bash
UPDATE_SNAPSHOTS=1 uv run pytest tests/test_eink_snapshots.py tests/test_eink_screens.py
```

Review the diff before committing — it's the only place a layout change is
visible.

## Adding an example

1. Record a session on the Pi: `uv run record-keeper -c config.toml --record session.wav`
2. Copy the WAV to this repo's root and run:

   ```bash
   uv run python scripts/export_example.py session.wav <discogs-release-id> <example-name>
   ```

3. Review the printed track starts and the generated `expected.json`:
   they're inferred (gap detection aligned against tracklist durations,
   including the loose music-density gaps the strict rules can't see;
   gapless segues extrapolated from durations and flagged `REVIEW`).
   `expected.json` is what the test asserts, so make sure it matches what
   actually happened in the session.
4. Run `uv run pytest tests/test_examples.py` and commit the directory.

After changing state machine/tracker/orchestrator behavior on purpose,
regenerate an example's `expected.json` by re-running the export (data.json
is stable for a given WAV) and review the diff; it documents exactly how
the behavior changed.
