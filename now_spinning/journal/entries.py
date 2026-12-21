from __future__ import annotations

import functools
import logging
import traceback
from dataclasses import MISSING, dataclass, field, fields
from types import UnionType
from typing import (
    Any,
    ClassVar,
    NewType,
    Self,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
)

from ..playback import credited, release_name


def time_base_keys() -> frozenset[str]:
    keys = {"t"}
    for entry in _every_entry(Entry):
        hints = _hints(entry)
        keys.update(f.name for f in fields(entry) if _is_elapsed(hints.get(f.name)))
    return frozenset(keys)


def _is_elapsed(hint: Any) -> bool:
    return hint is Elapsed or Elapsed in _union_members(hint)


@dataclass(frozen=True)
class Entry:
    kind: ClassVar[str]
    log_level: ClassVar[int] = logging.INFO

    def message(self) -> str:
        raise NotImplementedError


@dataclass(frozen=True)
class Unknown:
    kind: str
    raw: dict[str, Any]


def parse(raw: dict[str, Any]) -> Entry | Unknown:
    kind = raw.get("kind")
    entry_type = _type_of(kind) if isinstance(kind, str) else None
    if entry_type is None:
        return Unknown(kind=str(kind), raw=raw)
    return entry_type(**_values(entry_type, raw))


def _type_of(kind: str) -> type[Entry] | None:
    if kind not in _by_kind:
        _by_kind.clear()
        for entry in _every_entry(Entry):
            declared = getattr(entry, "kind", None)
            if isinstance(declared, str):
                _by_kind[declared] = entry
    return _by_kind.get(kind)


def _every_entry(base: type[Entry]) -> list[type[Entry]]:
    found: list[type[Entry]] = []
    for entry in base.__subclasses__():
        found.append(entry)
        found.extend(_every_entry(entry))
    return found


def _values(entry_type: type[Entry], raw: dict[str, Any]) -> dict[str, Any]:
    """The constructor's arguments, read from the line."""
    hints = _hints(entry_type)
    values: dict[str, Any] = {}
    for declared in fields(entry_type):
        if declared.name in raw:
            value = raw[declared.name]
            if get_origin(hints.get(declared.name)) is tuple and isinstance(
                value, list
            ):
                value = tuple(cast(list[Any], value))
            values[declared.name] = value
        elif _admits_none(hints.get(declared.name)):
            # The writer leaves a None off the line.
            values[declared.name] = None
        elif declared.default is MISSING and declared.default_factory is MISSING:
            raise ValueError(f"{entry_type.kind}: no {declared.name!r} on the line")
    return values


@functools.cache
def _hints(entry_type: type[Entry]) -> dict[str, Any]:
    return get_type_hints(entry_type)


Elapsed = NewType("Elapsed", float)
"""Seconds on the journal's time base, the ``t`` every entry is stamped with. A
monotonic moment is a float too, and a field typed float once took one, so only
the journal package produces an Elapsed."""

_by_kind: dict[str, type[Entry]] = {}
"""Rebuilt on a miss, because an entry type declared in another module registers only
once that module is imported."""


def _admits_none(hint: Any) -> bool:
    return type(None) in _union_members(hint)


def _union_members(hint: Any) -> tuple[Any, ...]:
    return get_args(hint) if get_origin(hint) in (UnionType, Union) else ()


SCHEMA = 2
"""Moves only when an existing kind changes incompatibly. A new kind or a new optional
field is additive, and readers skip what they do not know."""


@dataclass(frozen=True)
class ProcessStarted(Entry):
    kind = "process.started"
    version: str
    started_at: str
    config: dict[str, Any]
    previous: str | None = None
    schema: int = SCHEMA

    def message(self) -> str:
        if self.previous is not None:
            return "Journal continued from an earlier file" + detail(
                version=self.version, previous=self.previous
            )
        return "Now Spinning starting" + detail(version=self.version)


@dataclass(frozen=True)
class ProcessRunning(Entry):
    kind = "process.running"
    state: str

    def message(self) -> str:
        return "Now Spinning running" + detail(state=self.state)


@dataclass(frozen=True)
class ProcessStopped(Entry):
    kind = "process.stopped"
    reason: str
    """stopped | interrupted | crashed | audio_stalled"""
    error: str | None = None

    def message(self) -> str:
        return "Now Spinning stopped" + detail(reason=self.reason, error=self.error)


@dataclass(frozen=True)
class ProcessSignal(Entry):
    kind = "process.signal"
    signum: int

    def message(self) -> str:
        return "Received a signal; shutting down" + detail(signum=self.signum)


@dataclass(frozen=True)
class JournalHeld(Entry):
    kind = "journal.held"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Holding the journal until the record playing is identified"


@dataclass(frozen=True)
class JournalContinued(Entry):
    kind = "journal.continued"
    log_level = logging.DEBUG
    reason: str
    side: str | None = None

    def message(self) -> str:
        return "Journal continuing in the same file" + detail(
            reason=self.reason, side=self.side
        )


@dataclass(frozen=True)
class JournalSplit(Entry):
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
    log_level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Named the journal for the record playing" + detail(path=self.path)


@dataclass(frozen=True)
class ClockUnset(Entry):
    kind = "clock.unset"
    log_level = logging.WARNING
    now: str
    config_written_at: str

    def message(self) -> str:
        return (
            "System clock predates this config; event timestamps will be wrong "
            "until it syncs"
            + detail(now=self.now, config_written_at=self.config_written_at)
        )


@dataclass(frozen=True)
class RecordingRequested(Entry):
    kind = "recording.requested"
    record_s: float

    def message(self) -> str:
        return "Recording requested" + detail(record_s=f"{self.record_s:g}")


@dataclass(frozen=True)
class RecordingRefused(Entry):
    kind = "recording.refused"
    log_level = logging.WARNING
    reason: str
    detail: str

    def message(self) -> str:
        return "Recording refused" + detail(reason=self.reason, detail=self.detail)


@dataclass(frozen=True)
class WavStarted(Entry):
    kind = "wav.started"
    path: str

    def message(self) -> str:
        return "Recording audio" + detail(path=self.path)


@dataclass(frozen=True)
class WavFirstBlock(Entry):
    """Anchors the WAV's sample 0 on the time base."""

    kind = "wav.first_block"
    log_level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Recording wrote its first block" + detail(path=self.path)


@dataclass(frozen=True)
class WavContinued(Entry):
    """A recording a split moved into this file."""

    kind = "wav.continued"
    log_level = logging.DEBUG
    path: str
    first_block_t: Elapsed
    """Where its sample 0 is on the time base, from the wav.first_block the file before
    holds."""

    def message(self) -> str:
        return "Recording continues in this file" + detail(
            path=self.path, first_block_t=self.first_block_t
        )


@dataclass(frozen=True)
class WavPadded(Entry):
    kind = "wav.padded"
    log_level = logging.WARNING
    path: str
    padded_s: float
    """The audio dropped while the disk fell behind, written to the WAV as zeros."""

    def message(self) -> str:
        return "Recording fell behind the disk; zeros replace what it dropped" + detail(
            path=self.path, padded_s=f"{self.padded_s:.1f}"
        )


@dataclass(frozen=True)
class WavStopped(Entry):
    kind = "wav.stopped"
    path: str

    def message(self) -> str:
        return "Recording saved" + detail(path=self.path)


@dataclass(frozen=True)
class WavFailed(Entry):
    kind = "wav.failed"
    log_level = logging.ERROR
    path: str
    detail: str

    def message(self) -> str:
        return "Recording failed; the WAV is missing or incomplete" + detail(
            path=self.path, detail=self.detail
        )


@dataclass(frozen=True)
class ControlListening(Entry):
    kind = "control.listening"
    log_level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Listening for requests" + detail(path=self.path)


@dataclass(frozen=True)
class ControlUnavailable(Entry):
    kind = "control.unavailable"
    log_level = logging.WARNING
    path: str
    detail: str

    def message(self) -> str:
        return "Control socket unavailable; this process takes no requests" + detail(
            path=self.path, detail=self.detail
        )


@dataclass(frozen=True)
class ControlRequestMalformed(Entry):
    kind = "control.malformed"
    log_level = logging.WARNING

    def message(self) -> str:
        return "Control request malformed; it is ignored"


@dataclass(frozen=True)
class WebListening(Entry):
    kind = "web.listening"
    port: int

    def message(self) -> str:
        return "Serving the web app" + detail(port=self.port)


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
    log_level = logging.ERROR
    detail: str

    def message(self) -> str:
        return "Audio source stalled; the device must be reopened" + detail(
            detail=self.detail
        )


@dataclass(frozen=True)
class AudioDroppedBlocks(Entry):
    kind = "audio.dropped_blocks"
    log_level = logging.WARNING
    total: int
    since_last: int

    def message(self) -> str:
        return "Audio source dropped blocks; the interface may be failing" + detail(
            total=self.total, since_last=self.since_last
        )


@dataclass(frozen=True)
class OffloadTimedOut(Entry):
    kind = "offload.timed_out"
    log_level = logging.WARNING
    task: str
    waited_s: float

    def message(self) -> str:
        return "Gave up waiting on offloaded work" + detail(
            task=self.task, waited_s=f"{self.waited_s:.1f}"
        )


@dataclass(frozen=True, kw_only=True)
class Failure(Entry):
    error: str
    traceback: str | None = None

    @classmethod
    def of(cls, error: BaseException, **rest: Any) -> Self:
        return cls(
            error=repr(error),
            traceback="".join(traceback.format_exception(error)),
            **rest,
        )


@dataclass(frozen=True, kw_only=True)
class OffloadFailed(Failure):
    kind = "offload.failed"
    log_level = logging.ERROR
    task: str

    def message(self) -> str:
        return "Offloaded work failed" + detail(task=self.task, error=self.error)


@dataclass(frozen=True)
class OffloadStale(Entry):
    kind = "offload.stale"
    log_level = logging.DEBUG
    task: str
    reason: str

    def message(self) -> str:
        return "Dropped a result the session had moved past" + detail(
            task=self.task, reason=self.reason
        )


@dataclass(frozen=True)
class LoopBehind(Entry):
    kind = "loop.behind"
    log_level = logging.WARNING
    behind_s: float

    def message(self) -> str:
        return "The analysis loop fell a block behind; picking the cadence up here" + (
            detail(behind_s=f"{self.behind_s:.2f}")
        )


@dataclass(frozen=True)
class Levels(Entry):
    kind = "levels"
    log_level = logging.DEBUG
    block_ms: int
    dbfs: tuple[float, ...]
    floor: float | None = None

    def message(self) -> str:
        return f"Level {self.dbfs[-1]:.1f} dBFS" + detail(
            floor=_dbfs(self.floor) if self.floor is not None else None,
        )


@dataclass(frozen=True)
class TurntableTransitioned(Entry):
    kind = "turntable.transitioned"
    log_level = logging.DEBUG
    from_state: str
    to_state: str
    level_dbfs: float
    floor: float | None
    rule: str

    def message(self) -> str:
        return f"State {self.from_state} -> {self.to_state}" + detail(
            rule=self.rule,
            level=_dbfs(self.level_dbfs),
            floor=_dbfs(self.floor),
        )


@dataclass(frozen=True)
class TurntableWindowClosed(Entry):
    """A whole window of silence the turntable judged, whether or not a rule
    concluded on it."""

    kind = "turntable.window_closed"
    log_level = logging.DEBUG
    off_the_floor: float
    """The fraction of the window's blocks off the floor."""
    level_dbfs: float
    """The block the window closed on."""

    def message(self) -> str:
        return "Silence window closed" + detail(
            off_the_floor=round(self.off_the_floor, 2), level=_dbfs(self.level_dbfs)
        )


@dataclass(frozen=True)
class FloorAdoptionChanged(Entry):
    kind = "floor.adoption"
    log_level = logging.DEBUG
    adoption: str
    """none, quieter or any: what the noise floor may adopt from a quiet block."""

    def message(self) -> str:
        return "What the noise floor may adopt changed" + detail(adoption=self.adoption)


@dataclass(frozen=True)
class GapHeld(Entry):
    kind = "gap.held"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Holding silence until the gap proves real"


@dataclass(frozen=True)
class GapContinued(Entry):
    kind = "gap.continued"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Quiet again while arbitrating; still holding the original gap"


@dataclass(frozen=True)
class GapArbitrating(Entry):
    kind = "gap.arbitrating"
    log_level = logging.DEBUG
    presumed_rest: bool | None
    """Whether only an identification of another track makes the gap a boundary.
    Otherwise the music after it is presumed the next track. None in a journal
    written before it was recorded."""

    def message(self) -> str:
        return (
            "Holding the gap and its resume until identification arbitrates"
            + detail(presumed_rest=self.presumed_rest or None)
        )


@dataclass(frozen=True)
class GapDropped(Entry):
    kind = "gap.dropped"
    log_level = logging.DEBUG
    held: bool = False

    def message(self) -> str:
        which = "held gap" if self.held else "gap"
        return f"Dropped the {which}; the same track is still playing"


@dataclass(frozen=True)
class GapSettled(Entry):
    kind = "gap.settled"
    log_level = logging.DEBUG
    with_resume: bool

    def message(self) -> str:
        return "Emitted the held gap" + detail(with_resume=self.with_resume)


@dataclass(frozen=True)
class RunOutHeld(Entry):
    kind = "run_out.held"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Holding run-out until it persists"


@dataclass(frozen=True)
class RunOutDropped(Entry):
    kind = "run_out.dropped"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Dropped the run-out blip; playback resumed"


@dataclass(frozen=True)
class RunOutSettled(Entry):
    kind = "run_out.settled"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Run-out persisted; announcing it"


@dataclass(frozen=True)
class IdentifyScheduled(Entry):
    kind = "identify.scheduled"
    log_level = logging.DEBUG
    reason: str
    delay_s: float

    def message(self) -> str:
        return "Scheduled an identification" + detail(
            reason=self.reason, delay_s=f"{self.delay_s:.1f}"
        )


@dataclass(frozen=True)
class IdentifyRequest(Entry):
    kind = "identify.request"
    log_level = logging.DEBUG
    attempt: int
    seconds: float
    clip_start_t: Elapsed
    clip_end_t: Elapsed
    bytes: int
    rate: int | None = None
    samples: int | None = None
    channel_imbalance_db: float | None = None
    rms_dbfs: float | None = None
    """Of the clip as sent, in a band that is neither the trace's nor the whole
    spectrum, so it compares with neither."""
    peak_dbfs: float | None = None
    """Of the clip as sent, in a band that is neither the trace's nor the whole
    spectrum, so it compares with neither."""
    clamped: int | None = None
    antialias_loss_db: float | None = None
    """What the filter removed."""
    above_cutoff_db: float | None = None
    """What sat above the filter's cutoff, so a loss near zero beside a high cutoff
    reading is a filter that did not run."""
    late: bool | None = None
    """The track was already given up on."""
    stretch: float | None = None
    """How many times longer the clip as sent played than the audio it was made
    from, absent where it was sent as played."""

    def message(self) -> str:
        return "Sending a clip to the identifier" + detail(
            attempt=self.attempt,
            seconds=f"{self.seconds:.1f}",
            bytes=self.bytes,
            rms=None if self.rms_dbfs is None else _dbfs(self.rms_dbfs),
            peak=None if self.peak_dbfs is None else _dbfs(self.peak_dbfs),
            clamped=self.clamped or None,
            stretch=self.stretch,
        )


def _dbfs(level: float | None) -> str:
    return "none adopted" if level is None else f"{level:.1f} dBFS"


@dataclass(frozen=True)
class IdentifyReturned(Entry):
    kind = "identify.returned"
    log_level = logging.DEBUG
    recognized: bool
    latency_ms: int
    raw: dict[str, Any]

    def message(self) -> str:
        return "The identifier returned" + detail(
            recognized=self.recognized, latency_ms=self.latency_ms
        )


@dataclass(frozen=True)
class IdentifyUnrecognized(Entry):
    kind = "identify.unrecognized"
    attempt: int

    def message(self) -> str:
        return "The identifier recognized nothing" + detail(attempt=self.attempt)


@dataclass(frozen=True)
class IdentifyClipSaved(Entry):
    kind = "identify.clip_saved"
    log_level = logging.DEBUG
    attempt: int
    path: str

    def message(self) -> str:
        return "Saved a clip that failed" + detail(attempt=self.attempt, path=self.path)


@dataclass(frozen=True)
class IdentifyBelowMinConfidence(Entry):
    kind = "identify.below_min_confidence"
    artist: str
    title: str
    confidence: float
    min_confidence: float
    in_collection: bool
    title_form: str = "as_given"
    """The form of the title that found the reading: as_given, unqualified or qualifier.
    A form derived from the title must clear the full bar."""

    def message(self) -> str:
        return (
            "Identification below the confidence bar: "
            + release_name(self.artist, self.title)
            + detail(
                confidence=self.confidence,
                min_confidence=self.min_confidence,
                in_collection=self.in_collection,
                title_form=self.title_form if self.title_form != "as_given" else None,
            )
        )


@dataclass(frozen=True)
class IdentifyNotInCollection(Entry):
    kind = "identify.not_in_collection"
    artist: str
    title: str
    confidence: float | None = None
    low_confidence: bool | None = None
    """Below ``min_confidence``: held for the collection to gain the record, and
    never reported as what the track was identified as."""

    def message(self) -> str:
        return (
            "Not in the collection: "
            + release_name(self.artist, self.title)
            + detail(
                confidence=self.confidence,
                low_confidence=self.low_confidence,
            )
        )


@dataclass(frozen=True)
class IdentifyCreditWaived(Entry):
    """The title alone names the credited artist's work, so a credit that
    disagrees is a cover of it."""

    kind = "identify.credit_waived"
    confidence: float
    identified: str
    credited: str | None
    title: str

    def message(self) -> str:
        return (
            "Credit disagrees but the title names the credited artist's work "
            "alone; taking it for a cover"
            + detail(
                confidence=self.confidence,
                identified=self.identified,
                credited=self.credited,
                title=self.title,
            )
        )


@dataclass(frozen=True)
class IdentifyRejectedUnreachable(Entry):
    kind = "identify.rejected_unreachable"
    confidence: float
    reading: str
    playhead: str
    release_id: int | None = None
    """The reading's release, where it is another than the playhead's."""

    def message(self) -> str:
        return (
            "Reading below the full confidence bar is not reachable from the "
            "playhead; rejected"
            + detail(
                confidence=self.confidence,
                reading=self.reading,
                playhead=self.playhead,
                release_id=self.release_id,
            )
        )


@dataclass(frozen=True)
class IdentifyRejectedCredit(Entry):
    kind = "identify.rejected_credit"
    log_level = logging.DEBUG
    confidence: float
    identified: str
    """Who the identifier credits the identification to."""
    credited: str | None
    """Who the tracklist credits the track to."""
    agreement: float | None = None
    required: float | None = None

    def message(self) -> str:
        return "Rejected a weak reading; the credit disagrees" + detail(
            confidence=self.confidence,
            identified=self.identified,
            credited=self.credited,
            agreement=self.agreement,
            required=self.required,
        )


@dataclass(frozen=True)
class IdentifyAccepted(Entry):
    kind = "identify.accepted"
    release_id: int
    artist: str | None
    position: str
    title: str
    confidence: float | None = None
    play_offset_ms: int | None = None
    clip_end_ms: int | None = None
    """How far into the clip the region the identifier recognized ended, which
    play_offset_ms is measured against."""
    medley_part: int | None = None
    """Which part of a medley the identification and the track share, from 0, where one
    names a medley the other is part of."""
    low_confidence: bool | None = None
    """True where the answer was below the full confidence bar and owning the record
    admitted it."""

    def message(self) -> str:
        return (
            "Identified "
            + credited(self.artist, track_label(self.position, self.title))
            + detail(
                confidence=self.confidence,
                low_confidence=self.low_confidence,
                play_offset_ms=self.play_offset_ms,
                clip_end_ms=self.clip_end_ms,
                medley_part=self.medley_part,
            )
        )


@dataclass(frozen=True)
class IdentifyGaveUp(Entry):
    kind = "identify.gave_up"
    log_level = logging.WARNING
    attempts: int

    def message(self) -> str:
        return "Giving up on identification" + detail(attempts=self.attempts)


@dataclass(frozen=True)
class IdentifyRefused(Entry):
    kind = "identify.refused"
    log_level = logging.WARNING
    code: int
    detail: str
    cool_off_s: float

    def message(self) -> str:
        return "The identifier refused the request; cooling off" + detail(
            code=self.code, detail=self.detail, cool_off_s=f"{self.cool_off_s:.0f}"
        )


@dataclass(frozen=True)
class PlayheadUnsettled(Entry):
    kind = "playhead.unsettled"
    log_level = logging.DEBUG
    readings: int
    boundaries: int
    """Resumes spent waiting for a reading to be ruled out."""

    def message(self) -> str:
        return "Several readings fit this track; holding them" + detail(
            readings=self.readings, boundaries=self.boundaries
        )


@dataclass(frozen=True)
class PlayheadSettled(Entry):
    kind = "playhead.settled"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Took the likeliest reading; nothing told the readings apart"


@dataclass(frozen=True)
class PlayheadAssumed(Entry):
    """The identifier left a gap past the track's end unanswered."""

    kind = "playhead.assumed"
    log_level = logging.DEBUG
    release_id: int
    position: str
    title: str
    started_t: Elapsed

    def message(self) -> str:
        return (
            f"Assumed {track_label(self.position, self.title)} followed the gap; "
            "nothing identified it"
        )


@dataclass(frozen=True)
class PlayheadSeeded(Entry):
    kind = "playhead.seeded"
    log_level = logging.DEBUG
    release_id: int
    position: str
    title: str
    started_t: Elapsed
    duration_ms: int | None
    duration_source: str
    """tracklist | fingerprint | learned | none"""
    before_music_ms: int | None = None
    """How far inside the quiet the anchor fell. Absent where it fell on music."""
    before_silence_ms: int | None = None
    """How far before the quiet began the anchor fell, while the track before was still
    playing. Absent where it fell at or after it."""
    release_confirmed: bool | None = None
    """Set where identifications of two of its tracks fit this release alone."""

    def message(self) -> str:
        seeded = track_label(self.position, self.title)
        return f"Seeded the playhead at {seeded}" + detail(
            duration_ms=self.duration_ms,
            duration_source=self.duration_source,
            before_music_ms=self.before_music_ms,
            before_silence_ms=self.before_silence_ms,
            release_confirmed=self.release_confirmed,
        )


@dataclass(frozen=True)
class PlayheadResume(Entry):
    kind = "playhead.resume"
    log_level = logging.DEBUG
    gap: str
    advanced: bool
    ask: str | None
    offset_ms: int
    duration_ms: int | None
    release_id: int | None = None
    position: str | None = None
    """The track the playhead holds after the resume, which an advance moved."""

    def message(self) -> str:
        return "Judged the resume" + detail(
            gap=self.gap,
            advanced=self.advanced,
            ask=self.ask,
            offset_ms=self.offset_ms,
            duration_ms=self.duration_ms,
            position=self.position,
        )


@dataclass(frozen=True)
class PlayheadOverrun(Entry):
    kind = "playhead.overrun"
    position: str
    title: str
    offset_ms: int
    duration_ms: int
    overrun_s: float
    music_fraction: float | None = None
    """The fraction of blocks that were music, in the window near the track's end
    that came closest to a gap."""
    audible_fraction: float | None = None
    """The fraction of the same window's blocks that were audible."""

    def message(self) -> str:
        return (
            f"{track_label(self.position, self.title)} overran its expected duration "
            "with no gap; re-identifying"
            + detail(
                offset_ms=self.offset_ms,
                duration_ms=self.duration_ms,
                overrun_s=f"{self.overrun_s:.1f}",
                music_fraction=self.music_fraction,
                audible_fraction=self.audible_fraction,
            )
        )


@dataclass(frozen=True)
class PlayheadReset(Entry):
    kind = "playhead.reset"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Reset the playhead"


@dataclass(frozen=True)
class DurationDiscarded(Entry):
    kind = "duration.discarded"
    log_level = logging.DEBUG
    position: str
    reason: str
    """unanchored | anchor_before_silence | no_boundary | not_the_next_track
    | implausible | last_of_side"""
    observed_ms: int | None = None

    def message(self) -> str:
        return f"Discarded the time measured for {self.position}" + detail(
            reason=self.reason, observed_ms=self.observed_ms
        )


@dataclass(frozen=True)
class DurationObserved(Entry):
    kind = "duration.observed"
    log_level = logging.DEBUG
    release_id: int
    position: str
    observed_ms: int
    started_t: Elapsed | None = None
    """Where the span began: the track's anchor, moved to the music where it fell in
    the lead-in. Absent from a journal written before spans were journaled."""
    ended_t: Elapsed | None = None
    """Where the span closed: the next track's anchor, moved likewise."""

    def message(self) -> str:
        return "Observed a track duration" + detail(
            position=self.position, observed_ms=self.observed_ms
        )


@dataclass(frozen=True)
class CollectionRelease(Entry):
    kind = "collection.release"
    log_level = logging.DEBUG
    discogs_id: int
    artist: str | None
    title: str
    tracklist: tuple[dict[str, Any], ...]
    """Parsed tracks: position, side, index, title, duration_ms."""
    cover_image: str | None = None
    genres: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    date_added: str | None = None
    rating: int | None = None

    def message(self) -> str:
        return (
            "Release in play: "
            + release_name(self.artist, self.title)
            + detail(discogs_id=self.discogs_id, tracks=len(self.tracklist))
        )


@dataclass(frozen=True)
class RequestDeferred(Entry):
    kind = "request.deferred"
    log_level = logging.WARNING
    host: str
    path: str
    status: int
    wait_s: float
    waits: int
    """How many times this request has been deferred, this one included."""

    def message(self) -> str:
        return f"Request to {self.host} failed; sending it again" + detail(
            path=self.path,
            status=self.status,
            wait_s=f"{self.wait_s:.0f}",
            waits=self.waits,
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
    log_level = logging.WARNING

    def message(self) -> str:
        return "Collection fetch failed; keeping the current one" + detail(
            error=self.error
        )


@dataclass(frozen=True)
class WorkLearned(Entry):
    kind = "work.learned"
    log_level = logging.DEBUG
    credit: str
    title: str
    found: bool
    """False where nothing is filed under the title."""
    unambiguous: bool
    """Whether every work filed under the title is the artist's."""
    names: tuple[str, ...] = ()
    """The other names of the works credited to the artist."""

    def message(self) -> str:
        if not self.found:
            return f"Nothing is filed under {release_name(self.credit, self.title)}"
        return (
            f"Learned what is filed under {release_name(self.credit, self.title)}"
            + detail(unambiguous=self.unambiguous, names=len(self.names))
        )


@dataclass(frozen=True)
class DurationLearned(Entry):
    kind = "duration.learned"
    log_level = logging.DEBUG
    release_id: int
    tracks: int
    formats: tuple[str, ...] = ()
    """The formats of the pressing whose durations were learned."""

    def message(self) -> str:
        return "Learned track durations from a pressing filed elsewhere" + detail(
            release_id=self.release_id,
            tracks=self.tracks,
            formats=", ".join(self.formats),
        )


@dataclass(frozen=True, kw_only=True)
class DurationLearnFailed(Failure):
    kind = "duration.learn_failed"
    log_level = logging.WARNING
    release_id: int

    def message(self) -> str:
        return "Learning a release's durations failed; skipping it this pass" + detail(
            release_id=self.release_id, error=self.error
        )


@dataclass(frozen=True)
class DurationUnlearned(Entry):
    kind = "duration.unlearned"
    log_level = logging.DEBUG
    release_id: int
    reason: str
    """no_release where none is filed under the title, and tracklist_differs where none
    listed the same tracks."""

    def message(self) -> str:
        return "No pressing filed elsewhere lends its track durations" + detail(
            release_id=self.release_id, reason=self.reason
        )


@dataclass(frozen=True)
class WorkPass(Entry):
    kind = "work.pass"
    tracks: int

    def message(self) -> str:
        return "Learned the works behind the tracklists" + detail(tracks=self.tracks)


@dataclass(frozen=True, kw_only=True)
class WorkLearnFailed(Failure):
    kind = "work.learn_failed"
    log_level = logging.WARNING
    credit: str
    title: str

    def message(self) -> str:
        return (
            f"Learning what is filed under {release_name(self.credit, self.title)} "
            "failed; skipping it this pass" + detail(error=self.error)
        )


@dataclass(frozen=True, kw_only=True)
class WorkPassFailed(Failure):
    kind = "work.pass_failed"
    log_level = logging.WARNING

    def message(self) -> str:
        return "Learning the works stopped; the rest wait for the next pass" + detail(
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


@dataclass(frozen=True)
class CollectionAdditionsRequested(Entry):
    kind = "collection.additions_requested"
    fetched_s_ago: float | None
    """Since the collection last fetched, full or additions only, and None where
    it never has. An additions fetch before a restart is not counted, because
    the cache keeps only when the last full fetch ended."""

    def message(self) -> str:
        return "Asking for the collection's additions" + detail(
            fetched_s_ago=_whole_seconds(self.fetched_s_ago)
        )


@dataclass(frozen=True)
class CollectionAdditionsRefused(Entry):
    kind = "collection.additions_refused"
    allowed_in_s: float
    fetched_s_ago: float | None
    """As on ``collection.additions_requested``."""

    def message(self) -> str:
        return "Not fetching additions again so soon" + detail(
            allowed_in_s=f"{self.allowed_in_s:.0f}",
            fetched_s_ago=_whole_seconds(self.fetched_s_ago),
        )


def _whole_seconds(seconds: float | None) -> str | None:
    return None if seconds is None else f"{seconds:.0f}"


@dataclass(frozen=True, kw_only=True)
class CollectionAdditionsFailed(Failure):
    kind = "collection.additions_failed"
    log_level = logging.WARNING

    def message(self) -> str:
        return "Collection additions fetch failed" + detail(error=self.error)


@dataclass(frozen=True)
class CollectionAwaitingNew(Entry):
    kind = "collection.awaiting_new"
    artist: str | None
    title: str

    def message(self) -> str:
        return (
            "Holding an identification not in the collection until the "
            "collection grows: " + release_name(self.artist, self.title)
        )


@dataclass(frozen=True, kw_only=True)
class CacheUnwritable(Failure):
    kind = "cache.unwritable"
    log_level = logging.WARNING
    path: str

    def message(self) -> str:
        return "Cannot write the cache; it is kept in memory alone" + detail(
            path=self.path, error=self.error
        )


@dataclass(frozen=True)
class CacheWritable(Entry):
    kind = "cache.writable"
    path: str

    def message(self) -> str:
        return "Writing the cache again" + detail(path=self.path)


@dataclass(frozen=True, kw_only=True)
class CollectionCacheStale(Failure):
    kind = "collection.cache_stale"
    log_level = logging.WARNING
    releases: int

    def message(self) -> str:
        return "Discogs fetch failed; falling back to the expired cache" + detail(
            releases=self.releases, error=self.error
        )


@dataclass(frozen=True)
class EventDispatched(Entry):
    kind = "event.dispatched"
    event: str
    at: str

    def message(self) -> str:
        return f"Event {self.event}"


@dataclass(frozen=True)
class EventTrackIdentified(Entry):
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
class EventTrackEnded(Entry):
    kind = "event.track_ended"
    at: str
    side_ended: bool
    record_ended: bool = False
    """Left off by the journals of versions before it."""

    def message(self) -> str:
        return "Event track_ended" + detail(
            side_ended=self.side_ended or None, record_ended=self.record_ended or None
        )


@dataclass(frozen=True)
class EventPlaybackEnded(Entry):
    kind = "event.playback_ended"
    at: str
    record_ended: bool
    suggestion_release_id: int | None = None
    fact_shape: str | None = None

    def message(self) -> str:
        return "Event playback_ended" + detail(
            record_ended=self.record_ended,
            suggestion=self.suggestion_release_id,
            fact=self.fact_shape,
        )


@dataclass(frozen=True, kw_only=True)
class SinkFailed(Failure):
    kind = "sink.failed"
    log_level = logging.ERROR
    sink: str
    phase: str
    """start | handle | stop"""

    def message(self) -> str:
        return "Event sink failed" + detail(
            sink=self.sink, phase=self.phase, error=self.error
        )


@dataclass(frozen=True)
class WebhookPosted(Entry):
    kind = "webhook.posted"
    log_level = logging.DEBUG
    event: str
    attempt: int

    def message(self) -> str:
        return "Delivered the webhook" + detail(event=self.event, attempt=self.attempt)


@dataclass(frozen=True)
class WebhookDropped(Entry):
    kind = "webhook.dropped"
    log_level = logging.WARNING
    event: str
    attempts: int

    def message(self) -> str:
        return "Dropping the webhook after failed attempts" + detail(
            event=self.event, attempts=self.attempts
        )


@dataclass(frozen=True)
class HistoryListenRecorded(Entry):
    kind = "history.listen_recorded"
    log_level = logging.DEBUG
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
class HistoryFactRecorded(Entry):
    kind = "history.fact_recorded"
    log_level = logging.DEBUG
    path: str
    shape: str

    def message(self) -> str:
        return "Recorded the fact told in the history" + detail(
            shape=self.shape, file=self.path
        )


@dataclass(frozen=True)
class HistorySuggestionRecorded(Entry):
    kind = "history.suggestion_recorded"
    log_level = logging.DEBUG
    path: str
    release_id: int

    def message(self) -> str:
        return "Recorded the suggestion in the history" + detail(
            release_id=self.release_id, file=self.path
        )


@dataclass(frozen=True)
class HistoryListenCorrected(Entry):
    kind = "history.listen_corrected"
    log_level = logging.INFO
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
class HistorySideNamed(Entry):
    """The collection gained the record of a side already in the history."""

    kind = "history.side_named"
    log_level = logging.INFO
    path: str
    found: bool
    release_id: int
    artist: str | None
    title: str
    side: str
    started_at: str
    listens: int

    def message(self) -> str:
        where = detail(started_at=self.started_at, listens=self.listens, file=self.path)
        if not self.found:
            return "Left the history alone; the side to name is gone" + where
        return (
            f"Named side {self.side} of {release_name(self.artist, self.title)}"
            f" in the history{where}"
        )


def _listened(position: str | None, title: str | None) -> str:
    if position is None or title is None:
        return "an unidentified track"
    return track_label(position, title)


def track_label(position: str, title: str) -> str:
    return f'{position} "{title}"'


@dataclass(frozen=True)
class SuggestSuggested(Entry):
    kind = "suggest.suggested"
    release_id: int
    artist: str | None
    title: str
    affinity: float
    shared: tuple[str, ...] = ()
    last_played: str | None = None
    observed: bool = False
    held_back: bool = False

    def message(self) -> str:
        held = "; every record has been suggested lately" if self.held_back else ""
        return f"Suggested {release_name(self.artist, self.title)}{held}" + detail(
            affinity=self.affinity,
            shares=", ".join(self.shared) or None,
            last_played=self.last_played,
            observed=self.observed,
        )


@dataclass(frozen=True)
class SuggestNothing(Entry):
    kind = "suggest.nothing"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Nothing to suggest; the collection holds no other record"


@dataclass(frozen=True)
class PlaceUnresolved(Entry):
    kind = "places.unresolved"
    log_level = logging.DEBUG
    company: str

    def message(self) -> str:
        return "Nothing placeable in the address" + detail(company=self.company)


@dataclass(frozen=True)
class FactsTold(Entry):
    kind = "facts.told"
    text: str
    shape: str
    group: str
    passed_over: list[dict[str, str]] = field(default_factory=list)
    last_told: str | None = None
    """When the shape was last told about this record, where it was."""

    def message(self) -> str:
        return f"Side ends with {self.text}" + detail(
            shape=self.shape,
            group=self.group,
            considered=len(self.passed_over) + 1,
            last_told=self.last_told,
        )


@dataclass(frozen=True)
class FactsNothing(Entry):
    kind = "facts.nothing"
    log_level = logging.DEBUG
    reason: str
    shapes: int = 0

    def message(self) -> str:
        return "Nothing to say about the side that ended" + detail(
            reason=self.reason, shapes=self.shapes or None
        )


@dataclass(frozen=True)
class EinkUnavailable(Entry):
    kind = "eink.unavailable"
    log_level = logging.WARNING
    driver: str

    def message(self) -> str:
        return "e-ink driver unavailable; panel disabled" + detail(driver=self.driver)


@dataclass(frozen=True)
class EinkUnshapedText(Entry):
    kind = "eink.unshaped_text"
    log_level = logging.WARNING

    def message(self) -> str:
        return "Text shaping unavailable; the panel sets type unkerned" + detail(
            library="fribidi"
        )


@dataclass(frozen=True)
class EinkPainted(Entry):
    kind = "eink.painted"
    log_level = logging.DEBUG
    screen: str
    """card, blank, status:<kind>, or an idle screen's slot"""
    refresh: str
    """full | partial: the refresh the panel made, not the one asked for. A panel
    that cannot refresh in part right now flashes instead."""
    woke: bool = False
    cause: str = "event"
    """event | stop | request | grace | idle | tick | anti_burn_in | bar_completed"""

    def message(self) -> str:
        return "Painted the panel" + detail(
            screen=self.screen,
            refresh=self.refresh,
            woke=self.woke or None,
            cause=None if self.cause == "event" else self.cause,
        )


@dataclass(frozen=True)
class EinkStanding(Entry):
    kind = "eink.standing"
    log_level = logging.DEBUG
    screen: str
    standing_s: float

    def message(self) -> str:
        return "Leaving the screen standing before the idle rotation" + detail(
            screen=self.screen, standing_s=self.standing_s
        )


@dataclass(frozen=True)
class RenewalStarted(Entry):
    kind = "renewal.started"
    renewable: str

    def message(self) -> str:
        return "Renewing a cache on request" + detail(renewable=self.renewable)


@dataclass(frozen=True)
class RenewalFinished(Entry):
    kind = "renewal.finished"
    renewable: str
    error: str | None
    """None where it succeeded."""

    def message(self) -> str:
        finished = "Renewed a cache" if self.error is None else "Cache renewal failed"
        return finished + detail(renewable=self.renewable, error=self.error)


@dataclass(frozen=True)
class EinkQueued(Entry):
    kind = "eink.queued"
    slot: str
    replaced: str | None = None

    def message(self) -> str:
        return "Queued an idle screen" + detail(slot=self.slot, replaced=self.replaced)


@dataclass(frozen=True)
class EinkUnqueued(Entry):
    kind = "eink.unqueued"
    slot: str
    reason: str
    """canceled | nothing_to_show | failed"""

    def message(self) -> str:
        return "Dropped the queued idle screen" + detail(
            slot=self.slot, reason=self.reason
        )


@dataclass(frozen=True)
class EinkNight(Entry):
    kind = "eink.night"
    log_level = logging.DEBUG
    resumes_in_s: float

    def message(self) -> str:
        return "Holding the idle rotation for the night" + detail(
            resumes_in_s=self.resumes_in_s
        )


@dataclass(frozen=True)
class EinkSlept(Entry):
    kind = "eink.slept"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Slept the panel; waking it blanks it before it paints"


@dataclass(frozen=True, kw_only=True)
class EinkRenderFailed(Failure):
    kind = "eink.render_failed"
    log_level = logging.ERROR
    slot: str | None = None
    """The idle screen passed over, or None for a paint that is tried again."""

    def message(self) -> str:
        return "e-ink render failed" + detail(slot=self.slot, error=self.error)


@dataclass(frozen=True, kw_only=True)
class EinkPanelFailed(Failure):
    kind = "eink.panel_failed"
    log_level = logging.ERROR
    action: str

    def message(self) -> str:
        return "e-ink panel command failed" + detail(
            action=self.action, error=self.error
        )


@dataclass(frozen=True)
class EinkCloseSkipped(Entry):
    kind = "eink.close_skipped"
    log_level = logging.WARNING
    waited_s: float

    def message(self) -> str:
        return (
            "A refresh outlasted the shutdown grace; left the panel as it was "
            "rather than driving it from two threads"
            + detail(waited_s=f"{self.waited_s:.1f}")
        )


@dataclass(frozen=True)
class EinkCsUnparkable(Entry):
    kind = "eink.cs_unparkable"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Cannot park the e-ink chip select; the panel may gray when idle"


@dataclass(frozen=True, kw_only=True)
class ServiceNotifyFailed(Failure):
    kind = "service.notify_failed"
    log_level = logging.DEBUG

    def message(self) -> str:
        return "Could not notify the service manager" + detail(error=self.error)


@dataclass(frozen=True)
class CollectionReleaseUnavailable(Entry):
    kind = "collection.release_unavailable"
    release_id: int
    status: int

    def message(self) -> str:
        return "Skipped a release Discogs no longer serves" + detail(
            release_id=self.release_id, status=self.status
        )


@dataclass(frozen=True, kw_only=True)
class PlaceLookupFailed(Failure):
    kind = "places.lookup_failed"
    log_level = logging.WARNING
    company: str

    def message(self) -> str:
        return "Could not look a company's place up; leaving it unasked" + detail(
            company=self.company, error=self.error
        )


@dataclass(frozen=True, kw_only=True)
class WebhookFailed(Failure):
    kind = "webhook.failed"
    log_level = logging.ERROR
    event: str

    def message(self) -> str:
        return "Dropping the webhook after an error no retry answers" + detail(
            event=self.event, error=self.error
        )


@dataclass(frozen=True, kw_only=True)
class HistoryWriteFailed(Failure):
    kind = "history.write_failed"
    log_level = logging.ERROR
    write: str

    def message(self) -> str:
        return "Lost a history line" + detail(write=self.write, error=self.error)


def detail(**items: Any) -> str:
    parts = [
        f"{key}={_written(value)}" for key, value in items.items() if value is not None
    ]
    return f" ({', '.join(parts)})" if parts else ""


def _written(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value
