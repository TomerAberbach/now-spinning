"""One entry type per thing that can happen in a session.

Each declares its ``kind`` (the journal's dotted namespace), the log ``level``
its rendering goes out at, and a ``message`` — the terminal line. Keeping the
data and its rendering on the same object is what stops the log and the
journal from drifting apart.

Messages follow one shape: ``Statement[; consequence] [(key=value, ...)]``,
sentence case, no trailing period. Numbers and flags belong in the
trailing group, never in the prose. A release renders as ``Artist — "Title"``
and a track as ``A1 "Title"``. See docs/journal.md.
"""

from __future__ import annotations

import logging
import traceback
from dataclasses import MISSING, dataclass, field, fields
from typing import Any, ClassVar, NewType, Self, cast, get_origin, get_type_hints

# Journal schema version, written on session.started. Bumped only when an
# existing kind changes incompatibly; new kinds and new optional fields are
# additive and readers skip what they don't know.
SCHEMA = 2

# A moment on the journal's time base: seconds of audio since the process
# began, the ``t`` every entry is stamped with. The analysis runs on the
# monotonic clock, and a monotonic moment is a float too, so a field typed
# float admitted one and a journal read 1032601.767 beside a t of 945922.
# Only ``journal.elapsed`` produces an Elapsed, so a field typed with it
# cannot take a moment off the wrong clock.
Elapsed = NewType("Elapsed", float)


def time_base_keys() -> frozenset[str]:
    """Every entry field on the time base, by name, plus ``t`` itself.

    What a reader laying one journal onto another's origin must shift, read
    off the entry types rather than listed by hand, so a new Elapsed field
    is shifted without anyone remembering to add it.
    """
    keys = {"t"}
    for entry in _every_entry(Entry):
        hints = get_type_hints(entry)
        keys.update(f.name for f in fields(entry) if hints.get(f.name) is Elapsed)
    return frozenset(keys)


def _every_entry(base: type[Entry]) -> list[type[Entry]]:
    found: list[type[Entry]] = []
    for entry in base.__subclasses__():
        found.append(entry)
        found.extend(_every_entry(entry))
    return found


@dataclass(frozen=True)
class Unknown:
    """A line of a kind this reader predates, kept as it was read.

    The schema grows, and a reader that understands some kinds must still
    get those out of a journal written by a later version.
    """

    kind: str
    raw: dict[str, Any]


# Every kind, by name. Rebuilt when a kind is missing, because an entry type
# declared outside this module registers only once its module is imported.
_by_kind: dict[str, type[Entry]] = {}


def _type_of(kind: str) -> type[Entry] | None:
    if kind not in _by_kind:
        _by_kind.clear()
        for entry in _every_entry(Entry):
            declared = getattr(entry, "kind", None)
            if isinstance(declared, str):
                _by_kind[declared] = entry
    return _by_kind.get(kind)


def parse(raw: dict[str, Any]) -> Entry | Unknown:
    """The entry a journal line holds, of the type its ``kind`` declares.

    The line is built from the type's declared fields alone. A key the type
    does not declare is ignored, and a field the line lacks takes the type's
    default, so a journal written before a field was added still reads. A
    missing field with no default is a malformed line, and raises.

    JSON holds no tuples, so a field declared as one is read back as one,
    and an entry parsed from its own line compares equal to the one written.
    """
    kind = raw.get("kind")
    entry_type = _type_of(kind) if isinstance(kind, str) else None
    if entry_type is None:
        return Unknown(kind=str(kind), raw=raw)
    upgraded = entry_type.upgrade(raw)
    hints = get_type_hints(entry_type)
    values: dict[str, Any] = {}
    for declared in fields(entry_type):
        if declared.name in upgraded:
            value = upgraded[declared.name]
            if get_origin(hints.get(declared.name)) is tuple and isinstance(
                value, list
            ):
                value = tuple(cast(list[Any], value))
            values[declared.name] = value
        elif declared.default is MISSING and declared.default_factory is MISSING:
            raise ValueError(f"{kind}: no {declared.name!r} on the line")
    return entry_type(**values)


def detail(**items: Any) -> str:
    """Render the trailing ``(key=value, ...)`` group, dropping empty values.

    A bool renders lowercase, because a caller that forgets renders Python's
    ``True`` into a group every other flag spells ``true``.
    """
    parts = [
        f"{key}={_rendered(value)}" for key, value in items.items() if value is not None
    ]
    return f" ({', '.join(parts)})" if parts else ""


def _rendered(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _dbfs(level: float | None) -> str:
    return "unlearned" if level is None else f"{level:.1f} dBFS"


def _release(artist: str, title: str) -> str:
    return f'{artist} — "{title}"'


def track_label(position: str, title: str) -> str:
    return f'{position} "{title}"'


@dataclass(frozen=True)
class Entry:
    """Base for every journal entry."""

    kind: ClassVar[str]
    level: ClassVar[int] = logging.INFO

    def message(self) -> str:
        raise NotImplementedError

    @classmethod
    def upgrade(cls, raw: dict[str, Any]) -> dict[str, Any]:
        """The line as this version writes it, from one an earlier version
        wrote.

        A kind whose field was renamed overrides this to read the old key,
        so the rename is applied where the line is parsed and nowhere else.
        """
        return raw


@dataclass(frozen=True, kw_only=True)
class Failure(Entry):
    """Base for an entry reporting something that raised.

    ``of`` renders the exception the same way everywhere, so a new entry of
    this kind cannot spell the pair differently from the nine beside it.
    """

    error: str
    traceback: str | None = None

    @classmethod
    def of(cls, error: BaseException, **rest: Any) -> Self:
        return cls(
            error=repr(error),
            traceback="".join(traceback.format_exception(error)),
            **rest,
        )


# -- session ------------------------------------------------------------------


@dataclass(frozen=True)
class SessionStarted(Entry):
    """The header every journal file opens with.

    A process writes a succession of files, and each contains this so that any one
    of them reads, and replays, on its own. ``previous`` names the file
    before it, absent only on the first.
    """

    kind = "session.started"
    version: str
    started_at: str
    config: dict[str, Any]
    wav: str | None = None
    previous: str | None = None
    schema: int = SCHEMA

    def message(self) -> str:
        if self.previous is not None:
            return "Journal continued from an earlier file" + detail(
                version=self.version, previous=self.previous
            )
        return "Now Spinning starting" + detail(version=self.version, wav=self.wav)


@dataclass(frozen=True)
class SessionRunning(Entry):
    kind = "session.running"
    state: str

    def message(self) -> str:
        return "Now Spinning running" + detail(state=self.state)


@dataclass(frozen=True)
class SessionStopped(Entry):
    kind = "session.stopped"
    reason: str

    def message(self) -> str:
        return "Now Spinning stopped" + detail(reason=self.reason)


@dataclass(frozen=True)
class SessionSignal(Entry):
    kind = "session.signal"
    signum: int

    def message(self) -> str:
        return "Received a signal; shutting down" + detail(signum=self.signum)


# -- journal files ------------------------------------------------------------


@dataclass(frozen=True)
class JournalHeld(Entry):
    kind = "journal.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding the journal until the record playing is identified"


@dataclass(frozen=True)
class JournalContinued(Entry):
    kind = "journal.continued"
    level = logging.DEBUG
    reason: str
    side: str | None = None

    def message(self) -> str:
        return "Journal continuing in the same file" + detail(
            reason=self.reason, side=self.side
        )


@dataclass(frozen=True)
class JournalSplit(Entry):
    """Written last in the file being left, naming the one taking over."""

    kind = "journal.split"
    path: str
    reason: str

    def message(self) -> str:
        return "Journal continuing in a new file" + detail(
            path=self.path, reason=self.reason
        )


@dataclass(frozen=True)
class JournalNamed(Entry):
    kind = "journal.named"
    level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Named the journal for the record playing" + detail(path=self.path)


@dataclass(frozen=True)
class ClockUnset(Entry):
    kind = "clock.unset"
    level = logging.WARNING
    now: str
    config_written_at: str

    def message(self) -> str:
        return (
            "System clock predates this config; event timestamps will be wrong "
            "until it syncs"
            + detail(now=self.now, config_written_at=self.config_written_at)
        )


@dataclass(frozen=True)
class RecordingStarted(Entry):
    kind = "recording.started"
    path: str

    def message(self) -> str:
        return "Recording audio" + detail(path=self.path)


@dataclass(frozen=True)
class RecordingFirstBlock(Entry):
    """Anchors the WAV's sample 0 against the journal's clock.

    The recorder starts before the analysis loop, so the file's first sample
    is not ``t=0``; a replay aligning the two reads the offset from here.
    """

    kind = "recording.first_block"
    level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Recording captured its first block" + detail(path=self.path)


@dataclass(frozen=True)
class RecordingStopped(Entry):
    kind = "recording.stopped"
    path: str

    def message(self) -> str:
        return "Recording saved" + detail(path=self.path)


@dataclass(frozen=True)
class RecordingFailed(Entry):
    """The recorder's thread raised, so the WAV is missing or cut short.

    The session ran on regardless: a recording is a debugging aid, and its
    failure is not worth the session that would have been recorded.
    """

    kind = "recording.failed"
    level = logging.ERROR
    path: str
    detail: str

    def message(self) -> str:
        return "Recording failed; the WAV is missing or incomplete" + detail(
            path=self.path, detail=self.detail
        )


@dataclass(frozen=True)
class CollectionLoaded(Entry):
    kind = "collection.loaded"
    releases: int

    def message(self) -> str:
        return "Loaded the Discogs collection" + detail(releases=self.releases)


@dataclass(frozen=True)
class SourceExhausted(Entry):
    kind = "source.exhausted"

    def message(self) -> str:
        return "Source exhausted; stopping"


@dataclass(frozen=True)
class AudioStalled(Entry):
    kind = "audio.stalled"
    level = logging.ERROR
    detail: str

    def message(self) -> str:
        return "Capture stalled; the device must be reopened" + detail(
            detail=self.detail
        )


@dataclass(frozen=True)
class AudioDroppedBlocks(Entry):
    kind = "audio.dropped_blocks"
    level = logging.WARNING
    total: int
    since_last: int

    def message(self) -> str:
        return "Capture dropped blocks; the interface may be failing" + detail(
            total=self.total, since_last=self.since_last
        )


# -- offloaded work -----------------------------------------------------------


@dataclass(frozen=True)
class WorkTimedOut(Entry):
    kind = "work.timed_out"
    level = logging.WARNING
    work: str
    waited_s: float

    def message(self) -> str:
        return "Gave up waiting on offloaded work" + detail(
            work=self.work, waited_s=f"{self.waited_s:.1f}"
        )


@dataclass(frozen=True, kw_only=True)
class WorkFailed(Failure):
    kind = "work.failed"
    level = logging.ERROR
    work: str

    def message(self) -> str:
        return "Offloaded work failed" + detail(work=self.work, error=self.error)


@dataclass(frozen=True)
class WorkStale(Entry):
    kind = "work.stale"
    level = logging.DEBUG
    work: str
    reason: str

    def message(self) -> str:
        return "Dropped a result the session had moved past" + detail(
            work=self.work, reason=self.reason
        )


@dataclass(frozen=True)
class LoopBehind(Entry):
    kind = "loop.behind"
    level = logging.WARNING
    behind_s: float

    def message(self) -> str:
        return "The analysis loop fell a block behind; picking the cadence up here" + (
            detail(behind_s=f"{self.behind_s:.2f}")
        )


# -- levels and state ---------------------------------------------------------


@dataclass(frozen=True)
class Levels(Entry):
    """One second of the level trace: ten 100 ms blocks.

    The floor is sampled once, at the last block, because it moves far slower
    than a block and per-block copies would double the journal for nothing.
    The state is not here: it is a conclusion drawn a layer above the
    measurement, and joining the ``state.transition`` entries on ``t``
    recovers it.
    """

    kind = "levels"
    level = logging.DEBUG
    block_ms: int
    dbfs: tuple[float, ...]
    # Telemetry, and absent from a trace recovered from audio rather than
    # observed live.
    floor: float | None = None

    def message(self) -> str:
        return f"Level {self.dbfs[-1]:.1f} dBFS" + detail(
            floor=_dbfs(self.floor) if self.floor is not None else None,
        )


@dataclass(frozen=True)
class StateTransition(Entry):
    kind = "state.transition"
    level = logging.DEBUG
    prev: str
    next: str
    level_dbfs: float
    floor: float | None
    # Which rule concluded it. Three rules find a gap and two end a side, so
    # the states alone don't say what the machine read the signal as.
    rule: str = ""

    def message(self) -> str:
        return f"State {self.prev} -> {self.next}" + detail(
            rule=self.rule or None,
            level=_dbfs(self.level_dbfs),
            floor=_dbfs(self.floor),
        )


@dataclass(frozen=True)
class GapHeld(Entry):
    kind = "gap.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding silence until the gap proves real"


@dataclass(frozen=True)
class GapContinued(Entry):
    kind = "gap.continued"
    level = logging.DEBUG

    def message(self) -> str:
        return "Quiet again while arbitrating; still holding the original gap"


@dataclass(frozen=True)
class GapArbitrating(Entry):
    kind = "gap.arbitrating"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding the gap and its resume until identification arbitrates"


@dataclass(frozen=True)
class GapSuppressed(Entry):
    kind = "gap.suppressed"
    level = logging.DEBUG
    held: bool = False

    def message(self) -> str:
        which = "held gap" if self.held else "gap"
        return f"Suppressed the {which}; the same track is still playing"


@dataclass(frozen=True)
class GapFlushed(Entry):
    kind = "gap.flushed"
    level = logging.DEBUG
    with_resume: bool

    def message(self) -> str:
        return "Emitted the held gap" + detail(with_resume=self.with_resume)


@dataclass(frozen=True)
class RunOutHeld(Entry):
    kind = "runout.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding run-out until it persists"


@dataclass(frozen=True)
class RunOutSuppressed(Entry):
    kind = "runout.suppressed"
    level = logging.DEBUG

    def message(self) -> str:
        return "Suppressed the run-out blip; playback resumed"


@dataclass(frozen=True)
class RunOutConfirmed(Entry):
    kind = "runout.confirmed"
    level = logging.DEBUG

    def message(self) -> str:
        return "Run-out persisted; announcing it"


# -- identification -----------------------------------------------------------


@dataclass(frozen=True)
class IdentifyScheduled(Entry):
    kind = "identify.scheduled"
    level = logging.DEBUG
    reason: str
    delay_s: float

    def message(self) -> str:
        return "Scheduled an identification" + detail(
            reason=self.reason, delay_s=f"{self.delay_s:.1f}"
        )


@dataclass(frozen=True)
class IdentifyDeferred(Entry):
    kind = "identify.deferred"
    level = logging.DEBUG
    deferrals: int
    delay_s: float

    def message(self) -> str:
        return "Deferred the identification until the ring refills" + detail(
            deferrals=self.deferrals, delay_s=f"{self.delay_s:.1f}"
        )


@dataclass(frozen=True)
class IdentifyRequest(Entry):
    """The clip handed to the identifier, located in the recorded audio, and
    what it measures.

    ``clip_start_t``/``clip_end_t`` are journal time, so the exact audio it
    was given can be cut back out of the WAV.

    The rest is the clip itself, measured after every step that shaped it, so
    a fingerprint that missed can be told from a clip this process damaged.
    ``samples`` at ``rate`` is how much audio the ring held, which is short of
    ``seconds`` when the request came early. ``rms_dbfs`` and ``peak_dbfs``
    are of the clip as sent, whose band is neither the trace's nor the whole
    spectrum, so the two are not comparable.
    ``clamped`` counts the samples that would not fit int16, and the last two
    are what the anti-alias filter removed and what sat above its cutoff. A
    loss near zero beside a high ``above_cutoff_db`` is a filter that did not
    run.
    """

    kind = "identify.request"
    level = logging.DEBUG
    attempt: int
    seconds: float
    clip_start_t: Elapsed
    clip_end_t: Elapsed
    bytes: int
    # Absent on a journal written before the clip was measured, so None
    # rather than a zero that reads as a measurement.
    rate: int | None = None
    samples: int | None = None
    channel_imbalance_db: float | None = None
    rms_dbfs: float | None = None
    peak_dbfs: float | None = None
    clamped: int | None = None
    antialias_loss_db: float | None = None
    above_cutoff_db: float | None = None

    def message(self) -> str:
        return "Sending a clip to the identifier" + detail(
            attempt=self.attempt,
            seconds=f"{self.seconds:.1f}",
            bytes=self.bytes,
            rms=None if self.rms_dbfs is None else _dbfs(self.rms_dbfs),
            peak=None if self.peak_dbfs is None else _dbfs(self.peak_dbfs),
            clamped=self.clamped or None,
        )


@dataclass(frozen=True)
class IdentifyResponse(Entry):
    kind = "identify.response"
    level = logging.DEBUG
    matched: bool
    latency_ms: int
    raw: dict[str, Any]

    def message(self) -> str:
        return "The identifier responded" + detail(
            matched=self.matched, latency_ms=self.latency_ms
        )


@dataclass(frozen=True)
class IdentifyNoMatch(Entry):
    kind = "identify.no_match"
    attempt: int

    def message(self) -> str:
        return "No fingerprint match" + detail(attempt=self.attempt)


@dataclass(frozen=True)
class IdentifyBelowMinConfidence(Entry):
    """A guess held back by the confidence bar.

    Journaled with the guess itself: a correct one argues for a lower bar, a
    wrong one means the bar is working and the pressing is at fault.
    """

    kind = "identify.below_min_confidence"
    artist: str
    title: str
    confidence: float
    min_confidence: float
    # Whether a release answered to it at all, which is the plain fact a
    # reader needs. What bar that bought is a separate question:
    # ``dropped_qualifier`` is why a match in the collection can still be
    # held to the full bar, and folding the two together would have this say
    # nothing matched when something did.
    in_collection: bool
    dropped_qualifier: bool = False

    def message(self) -> str:
        return (
            "Match below the confidence bar: "
            + _release(self.artist, self.title)
            + detail(
                confidence=self.confidence,
                min_confidence=self.min_confidence,
                in_collection=self.in_collection,
                dropped_qualifier=self.dropped_qualifier
                if self.dropped_qualifier
                else None,
            )
        )


@dataclass(frozen=True)
class IdentifyNoCollectionMatch(Entry):
    kind = "identify.no_collection_match"
    artist: str
    title: str
    confidence: float | None = None

    def message(self) -> str:
        return (
            "No collection match: "
            + _release(self.artist, self.title)
            + detail(confidence=self.confidence)
        )


@dataclass(frozen=True)
class IdentifyRejectedUnreachable(Entry):
    kind = "identify.rejected_unreachable"
    confidence: float
    matched: str
    playhead: str

    def message(self) -> str:
        return (
            "Match below the full confidence bar is not reachable from the "
            "playhead; rejected"
            + detail(
                confidence=self.confidence,
                matched=self.matched,
                playhead=self.playhead,
            )
        )


@dataclass(frozen=True)
class IdentifyRejectedCredit(Entry):
    """A match on the in-collection floor whose credit does not agree.

    Owning the record is what lets a weak identification through, and a
    record credited to someone else is not the record it named.

    ``required`` is the bar the agreement was held to, which rises where the
    playhead constrains nothing and the credit is the whole of the check.
    """

    kind = "identify.rejected_credit"
    level = logging.DEBUG
    confidence: float
    identified: str  # who the identifier credits the recording to
    credited: str  # who the tracklist credits the track to
    agreement: float | None = None
    required: float | None = None

    def message(self) -> str:
        return "Dropped a weak match; the credit disagrees" + detail(
            confidence=self.confidence,
            identified=self.identified,
            credited=self.credited,
            agreement=self.agreement,
            required=self.required,
        )


@dataclass(frozen=True)
class IdentifyAcceptedLowConfidence(Entry):
    kind = "identify.accepted_low_confidence"
    confidence: float
    position: str

    def message(self) -> str:
        return (
            "Accepted below the full confidence bar; the release is in the "
            "collection" + detail(confidence=self.confidence, position=self.position)
        )


@dataclass(frozen=True)
class IdentifyAccepted(Entry):
    kind = "identify.accepted"
    release_id: int
    artist: str
    position: str
    title: str
    confidence: float | None = None
    play_offset_ms: int | None = None
    # How far into the clip the matched region ended, which the play offset is
    # measured against. Without it the anchor behind every start this seeds
    # cannot be checked against the audio, only re-derived from an assumption
    # about which end of the clip the offset refers to.
    sample_end_ms: int | None = None

    def message(self) -> str:
        return (
            f"Identified {self.artist} — {track_label(self.position, self.title)}"
            + detail(
                confidence=self.confidence,
                play_offset_ms=self.play_offset_ms,
                sample_end_ms=self.sample_end_ms,
            )
        )


@dataclass(frozen=True)
class IdentifyGaveUp(Entry):
    kind = "identify.gave_up"
    level = logging.WARNING
    attempts: int

    def message(self) -> str:
        return "Giving up on identification" + detail(attempts=self.attempts)


@dataclass(frozen=True)
class IdentifyRefused(Entry):
    kind = "identify.refused"
    level = logging.WARNING
    code: int
    detail: str
    cool_off_s: float

    def message(self) -> str:
        return "The identifier refused the request; pausing identification" + detail(
            code=self.code, detail=self.detail, cool_off_s=f"{self.cool_off_s:.0f}"
        )


# -- playhead and durations ----------------------------------------------------


@dataclass(frozen=True)
class PlayheadUnsettled(Entry):
    """More than one record on the shelf answers to what was identified.

    The likeliest is what the sinks are told; the rest are kept until a track
    only one of them has settles it. Every boundary until then asks for an
    identification, because reading a tracklist is what is in question.
    """

    kind = "playhead.unsettled"
    level = logging.DEBUG
    readings: int
    boundaries: int  # resumes spent so far waiting for one to be ruled out

    def message(self) -> str:
        return "Several records answer to this track; holding them" + detail(
            readings=self.readings, boundaries=self.boundaries
        )


@dataclass(frozen=True)
class PlayheadSettled(Entry):
    """The readings were given up on, and the likeliest taken as right."""

    kind = "playhead.settled"
    level = logging.DEBUG

    def message(self) -> str:
        return "Took the likeliest record; nothing told them apart"


@dataclass(frozen=True)
class PlayheadSeeded(Entry):
    """Where the playhead was placed, and what its duration is worth.

    ``duration_source`` decides whether the verify bands, the near-end gap
    rule and the overrun check are armed at all, and which of them may
    advance the playhead locally.

    ``before_music_ms`` is how far inside the quiet the anchor fell, absent
    where it fell on music. The anchor is not moved for it, because the
    moment it would be moved to is a level crossing and a debounce later than
    the attack. A large one on every track of a record says its offsets are
    being measured against a different edit.
    """

    kind = "playhead.seeded"
    level = logging.DEBUG
    release_id: int
    position: str
    title: str
    started_t: Elapsed  # the track's start
    duration_ms: int | None
    duration_source: str  # tracklist | fingerprint | none
    before_music_ms: int | None = None

    def message(self) -> str:
        seeded = track_label(self.position, self.title)
        return f"Seeded the playhead at {seeded}" + detail(
            duration_ms=self.duration_ms,
            duration_source=self.duration_source,
            before_music_ms=self.before_music_ms,
        )


@dataclass(frozen=True)
class PlayheadResume(Entry):
    kind = "playhead.resume"
    level = logging.DEBUG
    gap: str
    advanced: bool
    ask: str | None
    playhead_ms: int
    duration_ms: int | None

    def message(self) -> str:
        return "Judged the resume" + detail(
            gap=self.gap,
            advanced=self.advanced,
            ask=self.ask,
            playhead_ms=self.playhead_ms,
            duration_ms=self.duration_ms,
        )


@dataclass(frozen=True)
class PlayheadOverrun(Entry):
    kind = "playhead.overrun"
    position: str
    title: str
    playhead_ms: int
    duration_ms: int
    overrun_s: float

    def message(self) -> str:
        return (
            f"{track_label(self.position, self.title)} overran its expected duration "
            "with no gap; re-identifying"
            + detail(
                playhead_ms=self.playhead_ms,
                duration_ms=self.duration_ms,
                overrun_s=f"{self.overrun_s:.1f}",
            )
        )


@dataclass(frozen=True)
class PlayheadReset(Entry):
    kind = "playhead.reset"
    level = logging.DEBUG

    def message(self) -> str:
        return "Reset the playhead"


@dataclass(frozen=True)
class DurationDiscarded(Entry):
    """A track's playing time was measured and then thrown away.

    Journaled beside the observations that are kept, because a duration that
    never arrives is otherwise indistinguishable from one nobody measured,
    and the reasons are what say whether the timing model is working.
    """

    kind = "duration.discarded"
    level = logging.DEBUG
    position: str
    reason: str  # unanchored | no_boundary | not_the_next_track | implausible
    observed_ms: int | None = None

    def message(self) -> str:
        return f"Discarded the time measured for {self.position}" + detail(
            reason=self.reason, observed_ms=self.observed_ms
        )


@dataclass(frozen=True)
class DurationObserved(Entry):
    kind = "duration.observed"
    level = logging.DEBUG
    release_id: int
    position: str
    observed_ms: int

    def message(self) -> str:
        return "Observed a track duration" + detail(
            position=self.position, observed_ms=self.observed_ms
        )


@dataclass(frozen=True, kw_only=True)
class DurationCacheUnwritable(Failure):
    kind = "duration.cache_unwritable"
    level = logging.WARNING
    path: str

    def message(self) -> str:
        return "Cannot write the durations cache; durations are session-only" + detail(
            path=self.path, error=self.error
        )


@dataclass(frozen=True)
class DurationCacheWritable(Entry):
    kind = "duration.cache_writable"
    path: str

    def message(self) -> str:
        return "Writing the durations cache again" + detail(path=self.path)


# -- collection ---------------------------------------------------------------


@dataclass(frozen=True)
class CollectionRelease(Entry):
    """The tracklist in force for a release that has started playing.

    Which tracklist was in force decides the whole timing model, and a
    Discogs edit or an observed-duration overlay changes it under sessions
    that otherwise look alike. It is also everything an example needs to
    replay the session without reaching Discogs.
    """

    kind = "collection.release"
    level = logging.DEBUG
    discogs_id: int
    artist: str
    title: str
    # Parsed tracks, not raw Discogs entries: position, side, index, title,
    # duration_ms.
    tracklist: tuple[dict[str, Any], ...]
    cover_image: str | None = None
    # How Discogs files the record, and what the collection knows about this
    # copy of it: what a recommendation ranks on.
    genres: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    date_added: str | None = None
    rating: int | None = None

    def message(self) -> str:
        return (
            "Release in play: "
            + _release(self.artist, self.title)
            + detail(discogs_id=self.discogs_id, tracks=len(self.tracklist))
        )


@dataclass(frozen=True)
class CollectionFetchRequested(Entry):
    kind = "collection.fetch_requested"
    signum: int

    def message(self) -> str:
        return "Received a signal; fetching the collection" + detail(signum=self.signum)


@dataclass(frozen=True)
class CollectionFetched(Entry):
    kind = "collection.fetched"
    releases: int

    def message(self) -> str:
        return "Fetched the Discogs collection" + detail(releases=self.releases)


@dataclass(frozen=True, kw_only=True)
class CollectionFetchFailed(Failure):
    kind = "collection.fetch_failed"
    level = logging.WARNING

    def message(self) -> str:
        return "Collection fetch failed; keeping the current one" + detail(
            error=self.error
        )


@dataclass(frozen=True)
class CollectionAdditions(Entry):
    kind = "collection.additions"
    added: int
    releases: tuple[str, ...]

    def message(self) -> str:
        return (
            "Added to the collection: "
            + ", ".join(self.releases)
            + detail(added=self.added)
        )


@dataclass(frozen=True)
class CollectionNoAdditions(Entry):
    kind = "collection.no_additions"

    def message(self) -> str:
        return "No new releases in the Discogs collection"


@dataclass(frozen=True, kw_only=True)
class CollectionAdditionsFailed(Failure):
    kind = "collection.additions_failed"
    level = logging.WARNING

    def message(self) -> str:
        return "Collection additions fetch failed" + detail(error=self.error)


@dataclass(frozen=True)
class CollectionAwaitingNew(Entry):
    kind = "collection.awaiting_new"
    artist: str
    title: str

    def message(self) -> str:
        return (
            "Holding an unrecognized identification while the collection "
            "re-fetches: " + _release(self.artist, self.title)
        )


@dataclass(frozen=True, kw_only=True)
class CollectionCacheUnwritable(Failure):
    kind = "collection.cache_unwritable"
    level = logging.WARNING
    path: str

    def message(self) -> str:
        return "Cannot write the collection cache; it will be re-fetched" + detail(
            path=self.path, error=self.error
        )


@dataclass(frozen=True, kw_only=True)
class CollectionCacheStale(Failure):
    kind = "collection.cache_stale"
    level = logging.WARNING
    releases: int

    def message(self) -> str:
        return "Discogs fetch failed; falling back to the expired cache" + detail(
            releases=self.releases, error=self.error
        )


# -- output -------------------------------------------------------------------


@dataclass(frozen=True)
class EventDispatched(Entry):
    """What the sinks received, as against the machine's raw transition.

    The two differ whenever a gap or run-out is held, which is most of the
    interesting cases, so both are journaled. This is the entry for an event
    that contains nothing but its name and its moment: a playback started
    and a track started. An event that contains more has an entry of its
    own below, with the fields that exist for it.
    """

    kind = "event.dispatched"
    event: str
    at: str

    def message(self) -> str:
        return f"Event {self.event}"


@dataclass(frozen=True)
class TrackIdentifiedDispatched(Entry):
    """A track identified reached the sinks, with the track it named.

    ``corrects`` is whether the identification replaced an earlier
    conclusion rather than naming the track a start had already been
    reported for. It is the one break in the ordinary sequence of events,
    and a journal without it shows a boundary the sinks had to derive as a
    bare identification.
    """

    kind = "event.track_identified"
    at: str
    track_position: str
    track_title: str
    corrects: bool

    def message(self) -> str:
        return (
            "Event track_identified: "
            + track_label(self.track_position, self.track_title)
            + detail(corrects=self.corrects or None)
        )


@dataclass(frozen=True)
class TrackEndedDispatched(Entry):
    """A track ended reached the sinks, and whether it also ended the side,
    so a journal says what the sinks were told rather than only that they
    were told something."""

    kind = "event.track_ended"
    at: str
    side_ended: bool

    def message(self) -> str:
        return "Event track_ended" + detail(side_ended=self.side_ended or None)


@dataclass(frozen=True)
class PlaybackEndedDispatched(Entry):
    """A playback ended reached the sinks, with what the ending included:
    whether the record itself was over, the release suggested next, and the
    shape of the fact. A display draws an ending with any of these as the
    end of the side, so a journal without them shows the screen and not
    what put it there."""

    kind = "event.playback_ended"
    at: str
    record_ended: bool
    play_next_release_id: int | None = None
    fact_shape: str | None = None

    def message(self) -> str:
        return "Event playback_ended" + detail(
            record_ended=self.record_ended,
            play_next=self.play_next_release_id,
            fact=self.fact_shape,
        )


@dataclass(frozen=True, kw_only=True)
class SinkFailed(Failure):
    kind = "sink.failed"
    level = logging.ERROR
    sink: str
    phase: str  # start | handle | stop

    def message(self) -> str:
        return "Event sink failed" + detail(
            sink=self.sink, phase=self.phase, error=self.error
        )


@dataclass(frozen=True)
class WebhookPosted(Entry):
    kind = "webhook.posted"
    level = logging.DEBUG
    event: str
    attempt: int

    def message(self) -> str:
        return "Delivered the webhook" + detail(event=self.event, attempt=self.attempt)


@dataclass(frozen=True)
class WebhookDropped(Entry):
    kind = "webhook.dropped"
    level = logging.WARNING
    event: str
    attempts: int

    def message(self) -> str:
        return "Dropping the webhook after failed attempts" + detail(
            event=self.event, attempts=self.attempts
        )


def _listened(position: str | None, title: str | None) -> str:
    """The track a history line is of, or a label where nothing named it."""
    if position is None or title is None:
        return "an unidentified track"
    return track_label(position, title)


@dataclass(frozen=True)
class ListenRecorded(Entry):
    kind = "history.recorded"
    level = logging.DEBUG
    path: str
    seconds: float
    artist: str | None = None
    title: str | None = None
    position: str | None = None

    def message(self) -> str:
        return f"Recorded {_listened(self.position, self.title)} in the history" + (
            detail(artist=self.artist, file=self.path, seconds=round(self.seconds, 1))
        )


@dataclass(frozen=True)
class ListenCorrected(Entry):
    kind = "history.corrected"
    level = logging.INFO
    path: str
    found: bool
    artist: str | None = None
    title: str | None = None
    position: str | None = None

    def message(self) -> str:
        if not self.found:
            return "Left the history alone; the line to correct is gone" + detail(
                file=self.path
            )
        return f"Corrected the history to {_listened(self.position, self.title)}" + (
            detail(artist=self.artist, file=self.path)
        )


@dataclass(frozen=True)
class RecordSuggested(Entry):
    kind = "recommend.suggested"
    release_id: int
    artist: str
    title: str
    affinity: float
    shared: tuple[str, ...] = ()
    last_played: str | None = None
    observed: bool = False
    held_back: bool = False

    def message(self) -> str:
        held = "; every record has been suggested lately" if self.held_back else ""
        return f"Play next: {_release(self.artist, self.title)}{held}" + detail(
            affinity=self.affinity,
            shares=", ".join(self.shared) or None,
            last_played=self.last_played,
            observed=self.observed,
        )


@dataclass(frozen=True)
class NothingToSuggest(Entry):
    kind = "recommend.nothing"
    level = logging.WARNING

    def message(self) -> str:
        return "Nothing to suggest; the collection holds no other record"


@dataclass(frozen=True)
class PlaceUnresolved(Entry):
    kind = "facts.place_unresolved"
    level = logging.DEBUG
    company: str

    def message(self) -> str:
        return "Nothing placeable in the address" + detail(company=self.company)


@dataclass(frozen=True)
class SideFact(Entry):
    """What a side ended with, and what it beat.

    ``passed_over`` is every other shape that fired, in the order the
    ranking put them, each with its group. The ranking holds a shape said
    lately about this record behind everything else, then prefers the group
    used least recently, then the rarest shape, and a count alone leaves
    every one of those unanswerable: two archive facts in a row are a
    rotation that failed if a played shape was available and are the whole
    field if it was not.
    """

    kind = "facts.told"
    text: str
    shape: str
    group: str
    passed_over: list[dict[str, str]] = field(default_factory=list)

    def message(self) -> str:
        return f"Side ends with {self.text}" + detail(
            shape=self.shape,
            group=self.group,
            candidates=len(self.passed_over) + 1,
        )


@dataclass(frozen=True)
class NoSideFact(Entry):
    """Why a side ending got no sentence.

    A silence has two causes and they are not the same finding. The record
    is absent from the shelf the catalog reads, which is a collection that
    has not caught up. Or every shape was asked and every one declined,
    which is the catalog being too narrow for this record. An ending
    nothing identified is never asked about, so it leaves no entry.
    ``shapes`` is how many were asked, so a catalog that ran and found
    nothing is distinguishable from one that was never reached.
    """

    kind = "facts.nothing"
    level = logging.DEBUG
    reason: str
    shapes: int = 0

    def message(self) -> str:
        return "Nothing to say about the side that ended" + detail(
            reason=self.reason, shapes=self.shapes or None
        )


@dataclass(frozen=True)
class EinkUnavailable(Entry):
    kind = "eink.unavailable"
    level = logging.WARNING
    driver: str

    def message(self) -> str:
        return "e-ink driver unavailable; display disabled" + detail(driver=self.driver)


@dataclass(frozen=True)
class EinkUnshapedText(Entry):
    kind = "eink.unshaped_text"
    level = logging.WARNING

    def message(self) -> str:
        return "Text shaping unavailable; the panel sets type unkerned" + detail(
            library="fribidi"
        )


@dataclass(frozen=True)
class EinkPainted(Entry):
    """What reached the panel, and how it was drawn.

    A session otherwise records what the sinks were told and nothing about
    what any of them did with it, so a panel showing the wrong thing can only
    be diagnosed from what someone watching it reports.
    """

    kind = "eink.painted"
    level = logging.DEBUG
    screen: str  # card | status | blank, and a status's kind
    # The refresh the panel made, not the one it was asked for: a panel that
    # cannot refresh in part right now flashes instead, and a journal calling
    # that a partial leaves a flash nobody reading it can account for.
    refresh: str  # full | partial
    # Whether the panel was asleep until this refresh, which is what makes a
    # full one clear the screen to white before it draws.
    woke: bool = False
    # What asked for the draw. An event the sinks received, or one of the
    # sink's own timers: a grace elapsing on a held screen, a standing
    # screen's hold elapsing, a progress tick, the anti-burn-in pass, or a
    # held bar run out as music returned. A screen drawn a second after the
    # event that should have replaced it reads as the sink ignoring the
    # event unless the entry says a timer drew it.
    cause: str = (
        "event"  # event | grace | hold_elapsed | tick | anti_burn_in | bar_completed
    )

    def message(self) -> str:
        return "Drew the display" + detail(
            screen=self.screen,
            refresh=self.refresh,
            woke=self.woke or None,
            cause=None if self.cause == "event" else self.cause,
        )


@dataclass(frozen=True)
class EinkStanding(Entry):
    """A screen asking to be read was drawn, and the panel must blank after
    its hold.

    No event follows an ending, so the blank comes from the sink's own
    timer or not at all. Without this entry a screen that never blanked is
    an absence in the journal, which reads the same as a hold that was never
    meant to end.
    """

    kind = "eink.standing"
    level = logging.DEBUG
    screen: str
    hold_s: float

    def message(self) -> str:
        return "Holding the display before it blanks" + detail(
            screen=self.screen, hold_s=self.hold_s
        )


@dataclass(frozen=True)
class EinkSlept(Entry):
    """The panel powered down after a screen stood untouched.

    A journal otherwise shows a stretch of nothing, which reads the same as a
    display with nothing to draw and a display that stopped drawing.
    """

    kind = "eink.slept"
    level = logging.DEBUG

    def message(self) -> str:
        return "Slept the display; waking it clears the panel before it draws"


@dataclass(frozen=True, kw_only=True)
class EinkRenderFailed(Failure):
    kind = "eink.render_failed"
    level = logging.ERROR

    def message(self) -> str:
        return "e-ink render failed" + detail(error=self.error)


@dataclass(frozen=True, kw_only=True)
class EinkPanelFailed(Failure):
    kind = "eink.panel_failed"
    level = logging.ERROR
    action: str

    def message(self) -> str:
        return "e-ink panel command failed" + detail(
            action=self.action, error=self.error
        )


@dataclass(frozen=True)
class EinkCloseSkipped(Entry):
    kind = "eink.close_skipped"
    level = logging.WARNING
    waited_s: float

    def message(self) -> str:
        return (
            "A refresh outlasted the shutdown grace; left the panel unclosed "
            "rather than driving it from two threads"
            + detail(waited_s=f"{self.waited_s:.1f}")
        )


@dataclass(frozen=True)
class EinkCsUnparkable(Entry):
    kind = "eink.cs_unparkable"
    level = logging.DEBUG

    def message(self) -> str:
        return "Cannot park the e-ink chip select; the panel may gray when idle"


@dataclass(frozen=True)
class ServiceNotifyFailed(Entry):
    kind = "service.notify_failed"
    level = logging.DEBUG
    error: str

    def message(self) -> str:
        return "Could not notify the service manager" + detail(error=self.error)
