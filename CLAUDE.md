# Record Keeper

Turns a vinyl listening session into structured now-playing webhook events:
capture audio (line-level USB interface) → detect playback state → identify via ACRCloud →
resolve against the Discogs collection → POST JSON on every state transition.

## Commands

Everything runs through `uv` (the project's env/dependency manager):

```bash
uv sync                                # install runtime + dev deps (incl. dev group)
uv run record-keeper -c config.toml    # live capture
uv run record-keeper -c config.toml --file side-a.wav -v   # offline WAV replay
uv run pytest tests/test_machine.py    # run a single test file (prefer this)
uv run ruff format --check .           # formatting check (CI gate)
uv run ruff check .                    # lint (CI gate)
```

`ruff` does both formatting and linting; no black/flake8/isort.

## Layout

```
record_keeper/
  __main__.py        # CLI entry: parse args, load config, wire components, signals
  orchestrator.py    # the analysis/decision loop tying every subsystem together
  config.py          # pydantic-settings: config.toml + .env, validated at startup
  models.py          # State enum + Release/Track/Identification/NowPlaying/Transition
  audio/             # capture (ring buffer), levels (dBFS + noise floor), sampler, file replay
  identify/          # acrcloud.py: HMAC-signed multipart identify request (no SDK)
  catalog/           # discogs.py (fetch/cache/fuzzy-match) + tracklist.py (parse positions/durations)
  state/             # machine.py (transition rules) + tracker.py (local playhead)
  notify/            # webhook.py: payload build + background retry/backoff POST queue
tests/               # one test_*.py per module; no hardware or network needed
systemd/             # record-keeper.service unit for the Pi (runs via `uv run`)
config.example.toml  # copy to config.toml (gitignored); non-secret settings
.env.example         # copy to .env (gitignored); secrets only
```

## Conventions & constraints

- **Secrets live in `.env` only** (`ACR_*`, `DISCOGS_TOKEN`); `config.toml` holds
  non-secret settings. Both are gitignored; copy from the `*.example` files.
- **`sounddevice` and `discogs_client` are imported lazily** inside the functions
  that use them, not at module top, so the test suite and the file-replay path
  run without PortAudio/hardware or network. Keep new hardware/network imports
  lazy too.
- **`audio.capture.AudioSource` is a Protocol**; `DeviceCapture` (live) and
  `FileSource` (WAV replay) are interchangeable. Anything reading audio should
  depend on the protocol, not a concrete source.
- **State machine timing vs. timestamps:** `StateMachine.step` takes a *monotonic*
  `now` for all timing/debounce math; the emitted `Transition.at` is wall-clock
  (UTC) for the webhook `occurred_at`. Don't conflate the two clocks.
- **`run_out_groove` is reached directly from `playing`**, not via a second
  `inter_track_silence`: a quiet stretch is an inter-track gap mid-side but the
  run-out on the last track, distinguished by the tracker's `at_end_of_side`
  signal plus residual surface noise above the adaptive noise floor.
- **Identify once per track, then track locally:** Record Keeper calls ACRCloud
  on needle-down and on unexpected resumes; the `state/tracker.py` playhead
  advances side/track from the Discogs tracklist between identifications to keep
  API usage low. Don't add per-frame or periodic re-identification.
- Targets Python ≥3.11 (uses `StrEnum`, `datetime.UTC`, stdlib `tomllib`).
