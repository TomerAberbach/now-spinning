---
name: audit-recording
description: |
  Replay a recording on the Pi with real identifier calls and find what in the
  pipeline's logic makes it misbehave. Use when asked why a recording was not
  identified, was identified wrongly, or tracked strangely, or when asked to
  replay a recording to debug it.
argument-hint: '[recording] [what really played, or what looked wrong]'
allowed-tools:
  - Glob
  - Bash(scripts/pi/replay *)
  - Bash(scripts/debug/journal *)
  - Bash(scripts/debug/discogs *)
  - Bash(uv run python scripts/debug/refind.py *)
---

Replay a recording on the Pi with real identifier calls, compare the replay with
the live process it was recorded in, and find the pipeline logic behind what
went wrong. Report the cause and fix nothing unless the arguments or a
follow-up ask for a fix.

Arguments: $ARGUMENTS

- The arguments are optional
- They name the recording, describe what neither the audio nor the journal
  records, or both. That description is what really played or what looked wrong
  at the time
- With no recording named, take the newest WAV in `recordings/` that has a
  journal beside it

# Principles

- The original journal is the control, and the replay is the experiment. Base
  every finding on a difference between the two, never on the replay alone
- The replay starts cold where the live process was warm. It has no noise floor
  adopted, its playhead is empty, and the turntable starts idle. Rule the
  cold start out before calling a difference near the replay's start a finding
- The replay runs the current code, config and caches: what `scripts/pi/deploy`
  last installed, over a fresh copy of the live caches, under the live config
  with these changes:
  - `[webhook]`, `[eink]`, `[history]`, `[suggestions]` and `[facts]` are off,
    so the replay's endings carry no fact or suggestion and no sink entries
    appear
  - `[journal]` is on
  - `[discogs]`'s `cache_ttl_hours` and `min_additions_interval_s` are `1e9`,
    so the replay fetches nothing

  Expect those differences in `process.started`'s `config`. Compare its
  `version` and the rest of `config` across the two journals, and check
  whether the collection has added the release since the live process ran.
  Rule out each other difference before calling the code the cause
- The identifier may give different answers to the same clip. A replay that
  identifies what the live process missed, or misses what it found, proves
  nothing about the code unless the two clips cover the same span
- When the live process ran correctly, report that, and invent no findings

# Workflow

1. Find the recording and the journal the live process wrote while recording it.
   `scripts/pi/record` copies both into `recordings/`: `<stem>.wav`, or
   `<stem>.<n>.wav`, beside `<stem>.jsonl`. When the journal was still open, the
   copy includes the entries the process held after `journal.held`, and they may
   later have moved to the next journal. A recording not yet copied is in the
   Pi's journals directory under the same names. If no recording exists, tell
   the user to make one with `scripts/pi/record <seconds>` and stop. If the WAV
   has no journal beside it, tell the user the replay would have no control and
   stop
2. Read the original journal as a timeline: `scripts/debug/journal <path>`. Note
   `first_block_t`, the recording's sample 0 on the live process's time base:
   the `t` of the journal's `wav.first_block` entry. When the recording began in
   an earlier journal, this journal has a `wav.continued` entry instead, and
   that entry's `first_block_t` field holds the value. The audio before the
   split is then described by the earlier journal, which `process.started`'s
   `previous` names. Fetch it from the Pi with
   `scripts/debug/journal --save <copy.jsonl> <name>`, and follow `previous`
   back until a journal holds `wav.first_block`. These journals together are the
   control. Read `t` values with `--raw`, because the timeline rounds them to
   0.1 s. Note what went wrong, and at which `t`
3. Tell the user the replay runs as long as the recording and spends real
   identify attempts, then start `scripts/pi/replay <wav>` in the background. It
   prints the Pi paths of the journals the replay wrote
4. Save and read each replay journal:
   `scripts/debug/journal --save <copy.jsonl> <path>`. When the replay wrote
   several journals, they cover the recording in order and share one time base
5. Convert the replay's times to the live process's time base. The replay
   writes `process.running` once, in its first journal, just before it reads
   the WAV's first block. That entry's `t`, `process_running_t`, is sample 0
   on the replay's time base. A replay entry at `t` is at
   `t - process_running_t + first_block_t` in the live process
6. Compare the two journals in order, following "Reading the comparison":
   - each `turntable.transitioned` and its `rule`
   - each `identify.request`'s `clip_start_t` and `clip_end_t`
   - each `identify.returned`'s `recognized`, and the identifications in its
     `raw`
   - the acceptance entry after each outcome, such as `identify.accepted` or
     `identify.not_in_collection`
   - the `playhead.*` entries
7. Decide what the comparison shows, following "What the comparison decides",
   and trace the cause into the code. `now_spinning/CLAUDE.md` maps each concern
   to its package, and the code and its comments hold the rules it applies.
   Re-read a stretch of either journal with `--from`/`--to`, adding `--levels`
   when the cause is in the audio signal
8. Check the find and the releases locally, on the saved copies.
   `uv run python scripts/debug/refind.py <copy.jsonl>` re-runs the find and
   acceptance over a journal's recorded answers under the current code.
   `scripts/debug/discogs <release-id>` shows what the Discogs API serves for a
   release
9. Report, following "Reporting"

# Reading the comparison

- `.claude/skills/audit-journal/SKILL.md` describes what each entry kind
  contains and what has gone wrong before. Apply its "Reading a session" and
  "What to look for" sections to both journals
- Where the two journals agree, the audio and the code produce that outcome
- Where they differ, find the first entry at which they differ. Everything after
  it may follow from that entry alone, so explain that entry first
- Two clips cover the same span when their requests' `clip_start_t` and
  `clip_end_t` agree within half a second after conversion. They can't agree
  exactly: `wav.first_block` is stamped as the first block reaches the disk, a
  block or more after the device delivered it

# What the comparison decides

**The replay reproduces the failure.** The pipeline's logic produces it from
this audio. Find the entry where the decision went wrong and the rule that made
the decision. Check that rule against `now_spinning/analyze/CLAUDE.md` and the
module's comments.

**The replay identifies what the live process missed.** Compare the clip spans.
The same span answered differently shows the identifier's variance. A different
span means the pipeline asked at a different moment, and the transitions before
the request show why.

**The replay misses what the live process found, or goes wrong elsewhere.**
Rule out the cold start and the current code, config and caches first: a noise
floor not yet adopted, a needle drop the replay detected mid-track, a
changed threshold, a release added since. Report a difference as a finding only
when none of these explains it.

When no case fits, reason from the principles.

# Reporting

Open with the recording, its length, the journals compared, and one sentence on
whether the replay reproduced what went wrong.

Then the findings, worst first, each with:

- What went wrong, in one line
- The quoted evidence from both journals: the entries and their `t`, the
  replay's converted to the live process's time base. Give every measurement
  as a number
- Whether the comparison **proves** it or only **suggests** it. A failure the
  replay reproduces from the same clip span is proved. A cause neither journal
  records is suggested
- The rule behind it, and the module and function that apply it
- The fix, in one sentence, unapplied

Close with:

- How many identify attempts the replay spent
- What was checked and found correct
- What neither journal records, with the entry that would record it, proposed
  the way `audit-journal` proposes one

# Fixing mistakes

- `scripts/pi/replay` refused because the live config names paths outside the
  replay. Such a path points into the live install's cache or journals, so the
  replay would write to it. Tell the user which path, and stop
- The replay ran code older than the change under test. Say so in the report
  instead of deploying, because `scripts/pi/deploy` restarts the live service
