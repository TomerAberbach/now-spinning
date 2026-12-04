---
name: export-example
description: |
  Turn a session journal into a committed regression example, auditing it
  first and proposing any software fix rather than applying it.
argument-hint: '[journal] [example name]'
allowed-tools:
  - Read
  - Grep
  - Glob
  - Edit
  - Bash(scripts/debug/journal *)
  - Bash(scripts/debug/discogs *)
  - Bash(uv run python scripts/debug/export_example.py *)
  - Bash(uv run python scripts/debug/refind.py *)
  - Bash(scripts/test *)
  - Bash(UPDATE_SNAPSHOTS=1 scripts/test *)
  - Bash(scripts/format *)
  - Bash(scripts/lint *)
  - Bash(scripts/typecheck *)
---

Turn a session journal into a committed example under `examples/`.

Arguments: $ARGUMENTS

The arguments are optional, and are one or both of: which journal to export,
and what to call the example. With no journal named, take the newest on the Pi.
With no name, `export_example.py` slugifies the release's title.

# Principles

- An example is a committed assertion that the behaviour it records is correct.
  A session holding a bug becomes a test that requires the bug
- `expected.json` records what the pipeline produces today, not what it should
  produce. Nothing checks it
- Write `examples/<name>/` in full: the data, the expected events, the goldens.
  Propose every change outside it and wait to be told to make it. A fix to
  `now_spinning/`, to `tests/` or to a script waits however obvious it looks. An
  example is committed evidence of what the code did, and moving the code in the
  same change leaves it evidence of nothing
- The export measures rather than invents. Where it guessed, it marks the guess.
  Check every one, so everything the example asserts is verified

# Workflow

1. Audit the journal first, by loading this project's `audit-journal` skill.
   An example freezes the session's behaviour into a test, so find what the
   session got wrong before committing any of it
2. If the audit found a defect in `now_spinning/`, describe the fix and stop.
   Wait for the user to accept it before writing any code. They may instead
   export the example as it stands, recording the current behaviour to change
   later
3. Take the copy the audit saved in its own step 1. Fetch one only if there
   isn't one: `scripts/debug/journal --save <copy.jsonl> [name]`, naming a
   journal on the Pi or taking the newest. A local path needs no fetch
4. Export it:
   `uv run python scripts/debug/export_example.py <copy.jsonl> [name]`. This
   writes `examples/<name>/data.jsonl` and `examples/<name>/expected.json`.
   Export a full playthrough of one record alone. The script refuses a journal
   holding two records, nothing identified, or no level trace. A side broken off
   partway makes an example asserting that a fragment is the whole record
5. Review every start the export marked `REVIEW` and every track it reported as
   `NOT PLACED`, as in "Reviewing the truth". Correct them and re-run
   step 4, because `expected.json` comes from the starts as they stood
6. Read `expected.json` against the audit. Anything the audit called wrong is
   now an assertion in the file. Say so, and either propose the fix or record in
   the report why the example is being committed with the wrong behaviour in it
7. Generate the e-ink goldens, which a new example has none of:
   `UPDATE_SNAPSHOTS=1 scripts/test tests/notify/eink/test_eink_snapshots.py`.
   Then look at the PNGs it wrote under `examples/<name>/eink/`. They are
   committed as correct, so a screen that looks wrong is a finding
8. Run the four gates: `scripts/format`, `scripts/lint`, `scripts/typecheck`,
   `scripts/test`. See "When the replay fails" for what a failure means
9. Report what the example asserts, which starts you reviewed and corrected,
   and anything still outstanding for the user to decide

# Reviewing the truth

`export_example.py` prints each track start with how it was found, and marks the
ones that guess with `REVIEW`. `examples/CLAUDE.md` lists what to check for each
source, how to correct a start, and what to do with a track printed as
`NOT PLACED`.

# When the replay fails

`tests/test_examples.py` replays the example and compares the events against
`expected.json`. A failure right after an export means one of two things, and
they are fixed in opposite places:

- The export is wrong: a track start is misplaced, so the replay diverges from
  what the session did. Fix the truth and re-export
- The pipeline is wrong, or has changed: the replay is faithful and the events
  differ anyway. This is what an example reports on any other change, and the
  fix belongs in `now_spinning/`, proposed and not applied

Tell the two apart before touching anything: read what diverged and at what
`t`, and compare it against the audit from step 1. A divergence the audit
predicted is the pipeline; one it did not points to the export.

The e-ink snapshot test fails separately when goldens are missing, and step 7
generates them. It writes nothing unless `UPDATE_SNAPSHOTS=1` is set, so a
failure there means either the goldens have not been generated or a screen
changed.
