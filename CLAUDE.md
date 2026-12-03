# Now Spinning

A Python service for a Raspberry Pi that listens to a turntable, identifies what
record is playing against the user's Discogs collection, and reports it to a
webhook, a history file, and an e-ink panel.

## Project structure

```
now-spinning
├── now_spinning/   # The service, and the process that serves the web app
├── web/            # The web app's frontend
├── tests/          # Mirrors now_spinning/, one test_*.py per module
├── examples/       # Real album sessions the tests replay
├── docs/           # For users, not contributors
└── scripts/        # Each script's header has its usage
```

## Development

```sh
scripts/check                                   # Everything CI runs but the frontend.
                                                # Run before handing work back
scripts/check-web                               # The frontend's CI gates
scripts/test tests/analyze/test_turntable.py    # One test file

# Regenerate the e-ink goldens, then look at the diff
UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py tests/notify/eink/test_eink_screens.py

uv run now-spinning --replay side-a.wav -v      # Run over a recording, without hardware
```

- Run tests through `scripts/test`, never bare `pytest`. It finds the fribidi
  library, which the e-ink goldens need
- To debug what happened on the Pi, read its journal with `scripts/journal`. It
  holds every decision, so ask for a recording (`scripts/record-on-pi`) only to
  debug how the audio was measured
- Put a change on the Pi with `scripts/deploy-to-pi`. It refuses while a record
  plays, because a restart cuts the journal short

## Docs

- `docs/` holds what a user needs to operate Now Spinning, and one overview of
  how it works. Keep thresholds, rules, and code names out of it. They belong in
  the code and its comments
- Update `docs/data.md` when a webhook or history field changes, and
  `docs/usage.md` when a command or an idle screen does

## Glossary

@glossary.md
