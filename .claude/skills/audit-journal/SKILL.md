---
name: audit-journal
description: |
  Read a session journal and report what the pipeline got wrong or did
  suboptimally, with the evidence from the journal behind each finding.
argument-hint: '[journal] [what really played, or what to focus on]'
allowed-tools:
  - Read
  - Grep
  - Glob
  - Bash(scripts/debug/journal *)
  - Bash(scripts/debug/discogs *)
  - Bash(uv run python scripts/debug/refind.py *)
---

Read a session journal and report what the pipeline got wrong or did
suboptimally. Report, don't fix.

Arguments: $ARGUMENTS

The arguments are optional, and are one or both of: which journal to read, and
what a reader cannot get from the journal itself. The second matters more. A
journal contains what the pipeline concluded, never what was on the platter, so
"the side was Cool Is Just A Number side A" or "it showed end of side right
before With You" turns a guess into a check. The arguments may also narrow the
audit to one area, such as gap detection. Audit the whole journal unless they
narrow it.

# Principles

- A session that ran correctly is a real outcome. Don't manufacture findings
- The pipeline is allowed to be wrong once and correct itself. A wrong answer
  that the next identification fixes is a finding about latency rather than
  about correctness. Say so in the report
- Absence is a finding. An entry the journal should contain and lacks is worth
  as much as a wrong one, and so is a question the journal has no entry for at
  all: what the pipeline never writes down is what the next audit will be blind
  to too

# Workflow

1. Read the journal as a timeline, keeping a copy for step 5:
   `scripts/debug/journal --save <copy.jsonl> [name]`. With no name it takes the
   newest journal from the Pi `scripts/pi/env` names and prints which one it
   took. `NOW_SPINNING_PI` names another Pi, and `name` may be a file on the Pi
   or a local path. Read the whole journal before forming a view, then use
   `--from`/`--to` to re-read a window closely, and `--levels` when a finding
   turns on the signal rather than on the decisions
2. Establish what played, from the arguments where they give it, and otherwise
   from the identifications the session accepted. Where the two disagree, follow
   the arguments, because the journal is what is being audited
3. Walk the session start to finish and build the sequence of conclusions: the
   state transitions, what was identified and accepted, where the playhead went,
   what reached the sinks. See "Reading a session"
4. Check that sequence against "What to look for". For each candidate finding,
   go back to the journal and confirm it against the entries. Drop what the
   entries don't support
5. Re-run what can be re-run, on the copy from step 1.
   `uv run python scripts/debug/refind.py <copy.jsonl>` shows what the find and
   acceptance would make of the session's own answers as the code stands now, so
   it separates a bug that is still live from one already fixed.
   `scripts/debug/discogs <release-id>` shows what a release publishes, and
   settles whether a tracklist or the find was at fault. The release ID is the
   `release_id` on `identify.accepted` or `playhead.seeded`. Where a track went
   unidentified and the journal has `identify.clip_saved` entries,
   `scripts/debug/resend_clips.py` sends those clips to the identifier again.
   See "Resending a clip"
6. Report as in "Reporting". Fix nothing unless the arguments or a follow-up ask
   for it

# Resending a clip

Run `scripts/debug/resend_clips.py` on the Pi, which holds the clips, and the
keys in the install's `.env`. The `path` on `identify.clip_saved` is the clip's
file name:

```sh
source scripts/pi/env
ssh "$pi_host" "cd $pi_install && $pi_python $pi_src/scripts/debug/resend_clips.py clips/<path>"
```

`clips` is the default `[clips] dir`. The Pi keeps the newest `max_clips`, so a
clip an old journal names may be gone.

Each clip is sent as played, at each stretch the attempts take turns at, each
channel alone, and from later starts: about eight real identify calls. Pick the
one or two clips that bear on a finding, and
ask the user before running it. Read the outcome as evidence, because the
identifier can answer the same clip differently:

- A clip that identifies as played suggests the identifier's answer varies
- A clip that identifies only when stretched suggests the record plays off the
  speed of the identifier's copy. The attempts take turns at those stretches, so
  check the `stretch` on the session's `identify.request` entries
- A clip that identifies only in a variation suggests a cause in how the clip is
  made. Expect the same variation to identify other failed clips before
  proposing a change
- A clip that identifies in no variation suggests the identifier lacks the
  passage

# Reading a session

The `t` on every entry is seconds since the process began on the time base, a
monotonic clock or a replay's virtual one, and it is the clock to reason on. A
wall-clock `at` appears on dispatched events, and the two answer different
questions: `t` is when the pipeline concluded something; `at` is when a sink was
told.

`now_spinning/journal/entries.py` defines every entry kind and its fields. Some
contain more than their names suggest:

- `turntable.transitioned` contains a `rule` as well as the two states. Three
  rules conclude a gap and two end a side, so the states alone don't show which
  one fired
- `identify.returned` contains every identification the identifier ranked, which
  `scripts/debug/journal` expands. That ranking is the identifier's, and the
  reading accepted may come from an identification it ranked lower
- every identify call ends in exactly one outcome entry, and that entry records
  why the answer stood or was rejected. `identify.unrecognized` and
  `identify.refused` are ends in themselves. An answer that named a record is
  followed by one of `identify.accepted`, `identify.below_min_confidence`,
  `identify.not_in_collection`, `identify.rejected_credit` or
  `identify.rejected_unreachable`. `identify.accepted` sets `low_confidence`
  where an answer below `min_confidence` was admitted on owning the record.
  `identify.not_in_collection` sets it where such an answer is held until the
  collection gains its record, without standing as what the track was
  identified as. `identify.gave_up` follows the last ordinary attempt. With
  nothing tracked, up to three late attempts follow it, each scheduled with the
  reason `late_attempt` and requested with `late` set
- `event.dispatched` is what the sinks were told, and what the panel or a
  webhook acted on. It can differ from what the turntable concluded. The
  difference is a hold, or the reporter answering `side_ended` from where the
  playhead was as the track ended rather than from the state that followed

`now_spinning/analyze/CLAUDE.md` and the comments in that directory contain the
rules the pipeline is meant to follow. When something in the journal looks
wrong, look there for the rule it breaks.

# What to look for

Each of these has happened. Check the session against all of them, and say in
the report which you checked and found correct.

**A wrong track or a wrong record.** Compare what was accepted against what
played. Read the identifications in `identify.returned`: the find may have
answered a reading for one the identifier ranked below its first, or found a
title the identification never contained, once a trailing qualifier was dropped
and "Song (Intro)" found "Song". A confident answer for a record that is not in
the collection can still find a title that is.

**A weak answer let through.** An answer below `min_confidence` is admitted down
to `min_confidence_in_collection` on the strength of owning the record, and
requires the artist credit to agree and the playhead to be able to reach the
track. A live performance by an unrelated act once found a one-word title at
that bar. Check the confidence against both bars, and check whether the record
was tracked at the time: a weak answer at a needle drop has no playhead to
constrain it.

**A record the collection lacked.** An answer that clears
`min_confidence_in_collection` and finds no release is held, and asks Discogs
for the collection's additions. Follow each `identify.not_in_collection` to the
`collection.additions_requested` or `collection.additions_refused` beside it,
whose `fetched_s_ago` is how long before then the collection last fetched. An
answer held while a fetch is already asked for writes only
`collection.awaiting_new`, and one with `low_confidence` while a confident
answer is held writes neither, because it is not held. Then follow it to the `collection.additions` that
should name the record. A record the user says they own that no fetch turned
up is a finding.

**A state the signal doesn't support.** A transition whose `rule` fires on a
level that was still music, or on quiet too brief to mean anything. Re-read the
window with `--levels` before calling it: a decrescendo through the deadband
counts as quiet to the timer, and one dip can end a side.

**A value read on the wrong side of a hold.** A `gap.held` or `run_out.held`
settles later, and the session moves in between. Anything the settled event
reports must describe the moment of the hold: check `event.dispatched`'s
`side_ended` against where the playhead was when the quiet began, not where it
is when it settles.

**Boundaries found late or expensively.** A `playhead.overrun` means the gap
rules missed the boundary and the overrun check caught it, at the cost of an
identify call and a track start reported about `max_overrun_s` late. One or two
in a side are normal. An overrun on most of a side's tracks is a finding about
gap detection on that pressing.

**Wasted identify calls.** Count `identify.request` against `identify.accepted`.
Look for calls on a track already identified, attempts after the answer was
already right, and calls spent while the answer could not have been used. Late
attempts on a track with nothing tracked are expected.

**Durations lost.** A `duration.discarded` records why one was discarded. A
boundary with neither that entry nor `duration.observed` had no span open.
Durations that never accumulate leave the timing model disarmed on the next
playback.

**A hold that settled wrongly.** A `gap.dropped` that should have been real,
a `run_out.held` that never settled, a `playhead.unsettled` that never
narrowed, a journal that split where it should have continued, or continued
where it should have split.

**What the sinks were told.** `event.dispatched` is what left the process. Look
for a correction arriving late, an event whose snapshot disagrees with the
entries behind it, a `side_ended` on a track that was not the side's last, or a
playback started and ended around a lift that put no music on the platter.

This list isn't exhaustive. Reason from those rules when none of these fits.

# Reporting

Open with the journal you read, what played, and how the session went in a
sentence: how many tracks were identified, how many identify calls that took,
and whether the side tracked correctly.

Then the findings, worst first, each with:

- What went wrong, in one line
- The evidence: the entries and their `t` values, quoted. Give every measurement
  as a number, not an adjective
- Whether the journal **proves** it or only **suggests** it. It proves what the
  entries state, and suggests what they are consistent with. A wrong
  identification is proved; a cause behind it that the journal doesn't record is
  suggested
- Whether it is still live, where `scripts/debug/refind.py` or the current code
  can answer
- What would fix it, in a sentence, without fixing it

Close with what you checked and found correct, so the report covers the whole
session rather than the parts that failed.

Then close with what the journal could not answer, and propose the entry that
would answer it next time, in a sentence, without adding it. Name what it would
carry and where it goes: a new kind in `journal/entries.py`, a field on a kind
that already exists, or an entry some layer concludes and never writes. A
finding the report could only call suggested is where to look, because what
made it unprovable is a measurement nobody wrote down. Every process journals
what it decides, so an audit that had to infer a decision found a gap in that.
Propose it like a fix, and leave it there unless the arguments or a follow-up
ask for it.

# Worth keeping as an example

Close by saying whether the session should become a committed example, and
offer the `export-example` skill when it should.

Only a full playthrough qualifies: every side of every record in the release,
each played through to its end. A release spanning two records needs all four
sides. A side lifted partway, a side played twice while the other never
went on, or a session the needle was lifted out of is not a playthrough, and
an example built from one asserts that a fragment is the whole record.

The journal answers this. Take the tracklist from `collection.release`, and
check that every side it lists appears in the session, each reaching its last
track and ending in a run-out or a stop rather than in a lift mid-side.

A session that qualifies but that the audit found faults in is still worth
raising, with the faults named: what it becomes is a test asserting the faults
are correct, so exporting it is a decision to make deliberately rather than by
default.
