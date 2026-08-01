"""One record type per thing that can happen in a session.

Each declares its ``kind`` (the journal's dotted namespace), the log ``level``
its rendering goes out at, and a ``message`` — the terminal line. Keeping the
data and its rendering on the same object is what stops the log and the
journal from drifting apart.

Messages follow one shape: ``Statement[; consequence] [(key=value, ...)]``,
sentence case, no trailing period. Numbers, scores and flags belong in the
trailing group, never in the prose. A release renders as ``Artist — "Title"``
and a track as ``A1 "Title"``. See docs/journal.md.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, ClassVar, cast

from ..catalog.release import Release, Track

# Journal schema version, carried on session.started. Bumped only when an
# existing kind changes incompatibly; new kinds and new optional fields are
# additive and readers skip what they don't know.
SCHEMA = 1


def detail(**items: Any) -> str:
    """Render the trailing ``(key=value, ...)`` group, dropping empty values."""
    parts = [f"{key}={value}" for key, value in items.items() if value is not None]
    return f" ({', '.join(parts)})" if parts else ""


def _dbfs(level: float | None) -> str:
    return "unlearned" if level is None else f"{level:.1f} dBFS"


def _release(artist: str, title: str) -> str:
    return f'{artist} — "{title}"'


def track_label(position: str, title: str) -> str:
    return f'{position} "{title}"'


def _flag(value: bool) -> str:
    return "true" if value else "false"


@dataclass(frozen=True)
class Record:
    """Base for every journal record."""

    kind: ClassVar[str]
    level: ClassVar[int] = logging.INFO

    def message(self) -> str:
        raise NotImplementedError


# -- session ------------------------------------------------------------------


@dataclass(frozen=True)
class SessionStarted(Record):
    """The header every journal file opens with.

    A run writes a succession of files, and each carries this so that any one
    of them reads — and replays — on its own. ``previous`` names the file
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
            return "Journal continuing in a new file" + detail(
                version=self.version, previous=self.previous
            )
        return "Record Keeper starting" + detail(version=self.version, wav=self.wav)


@dataclass(frozen=True)
class SessionRunning(Record):
    kind = "session.running"
    state: str

    def message(self) -> str:
        return "Record Keeper running" + detail(state=self.state)


@dataclass(frozen=True)
class SessionStopped(Record):
    kind = "session.stopped"
    reason: str

    def message(self) -> str:
        return "Record Keeper stopped" + detail(reason=self.reason)


@dataclass(frozen=True)
class SessionSignal(Record):
    kind = "session.signal"
    signum: int

    def message(self) -> str:
        return "Received a signal; shutting down" + detail(signum=self.signum)


# -- journal files ------------------------------------------------------------


@dataclass(frozen=True)
class JournalHeld(Record):
    kind = "journal.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding the journal until the record playing is identified"


@dataclass(frozen=True)
class JournalContinued(Record):
    kind = "journal.continued"
    level = logging.DEBUG
    reason: str
    side: str | None = None

    def message(self) -> str:
        return "Journal continuing in the same file" + detail(
            reason=self.reason, side=self.side
        )


@dataclass(frozen=True)
class JournalSplit(Record):
    """Written last in the file being left, naming the one taking over."""

    kind = "journal.split"
    path: str
    reason: str

    def message(self) -> str:
        return "Journal continuing in a new file" + detail(
            path=self.path, reason=self.reason
        )


@dataclass(frozen=True)
class JournalNamed(Record):
    kind = "journal.named"
    level = logging.DEBUG
    path: str

    def message(self) -> str:
        return "Named the journal for the record playing" + detail(path=self.path)


@dataclass(frozen=True)
class ClockUnset(Record):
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
class RecordingStarted(Record):
    kind = "recording.started"
    path: str

    def message(self) -> str:
        return "Recording audio" + detail(path=self.path)


@dataclass(frozen=True)
class RecordingFirstBlock(Record):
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
class RecordingStopped(Record):
    kind = "recording.stopped"
    path: str

    def message(self) -> str:
        return "Recording saved" + detail(path=self.path)


@dataclass(frozen=True)
class CollectionLoaded(Record):
    kind = "collection.loaded"
    releases: int

    def message(self) -> str:
        return "Loaded the Discogs collection" + detail(releases=self.releases)


@dataclass(frozen=True)
class SourceExhausted(Record):
    kind = "source.exhausted"

    def message(self) -> str:
        return "Source exhausted; stopping"


@dataclass(frozen=True)
class AudioStalled(Record):
    kind = "audio.stalled"
    level = logging.ERROR
    detail: str

    def message(self) -> str:
        return "Capture stalled; the device must be reopened" + detail(
            detail=self.detail
        )


@dataclass(frozen=True)
class AudioOverruns(Record):
    kind = "audio.overruns"
    level = logging.WARNING
    total: int
    since_last: int

    def message(self) -> str:
        return "Capture dropped blocks; the interface may be failing" + detail(
            total=self.total, since_last=self.since_last
        )


# -- offloaded work -----------------------------------------------------------


@dataclass(frozen=True)
class WorkTimedOut(Record):
    kind = "work.timed_out"
    level = logging.WARNING
    work: str
    waited_s: float

    def message(self) -> str:
        return "Gave up waiting on offloaded work" + detail(
            work=self.work, waited_s=f"{self.waited_s:.1f}"
        )


@dataclass(frozen=True)
class WorkFailed(Record):
    kind = "work.failed"
    level = logging.ERROR
    work: str
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Offloaded work failed" + detail(work=self.work, error=self.error)


@dataclass(frozen=True)
class WorkStale(Record):
    kind = "work.stale"
    level = logging.DEBUG
    work: str
    reason: str

    def message(self) -> str:
        return "Dropped a result the session had moved past" + detail(
            work=self.work, reason=self.reason
        )


@dataclass(frozen=True)
class LoopBehind(Record):
    kind = "loop.behind"
    level = logging.WARNING
    behind_s: float

    def message(self) -> str:
        return "The analysis loop fell a block behind; picking the cadence up here" + (
            detail(behind_s=f"{self.behind_s:.2f}")
        )


# -- levels and state ---------------------------------------------------------


@dataclass(frozen=True)
class Levels(Record):
    """One second of the level trace: ten 100 ms blocks.

    The floor is sampled once, at the last block, because it moves far slower
    than a block and per-block copies would double the journal for nothing.
    The state is not here: it is a conclusion drawn a layer above the
    measurement, and joining the ``state.transition`` records on ``t``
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
class StateTransition(Record):
    kind = "state.transition"
    level = logging.DEBUG
    prev: str
    next: str
    at: str
    level_dbfs: float
    floor: float | None

    def message(self) -> str:
        return f"State {self.prev} -> {self.next}" + detail(
            level=_dbfs(self.level_dbfs), floor=_dbfs(self.floor)
        )


@dataclass(frozen=True)
class GapHeld(Record):
    kind = "gap.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding silence until the gap proves real"


@dataclass(frozen=True)
class GapContinued(Record):
    kind = "gap.continued"
    level = logging.DEBUG

    def message(self) -> str:
        return "Quiet again while arbitrating; still holding the original gap"


@dataclass(frozen=True)
class GapArbitrating(Record):
    kind = "gap.arbitrating"
    level = logging.DEBUG
    resume: str

    def message(self) -> str:
        return "Holding the gap and its resume until identification arbitrates" + (
            detail(resume=self.resume)
        )


@dataclass(frozen=True)
class GapSuppressed(Record):
    kind = "gap.suppressed"
    level = logging.DEBUG
    resume: str | None
    held: bool = False

    def message(self) -> str:
        which = "held gap" if self.held else "gap"
        return f"Suppressed the {which}; the same track is still playing" + detail(
            resume=self.resume
        )


@dataclass(frozen=True)
class GapFlushed(Record):
    kind = "gap.flushed"
    level = logging.DEBUG
    with_resume: bool

    def message(self) -> str:
        return "Emitted the held gap" + detail(with_resume=_flag(self.with_resume))


@dataclass(frozen=True)
class RunOutHeld(Record):
    kind = "runout.held"
    level = logging.DEBUG

    def message(self) -> str:
        return "Holding run-out until it persists"


@dataclass(frozen=True)
class RunOutSuppressed(Record):
    kind = "runout.suppressed"
    level = logging.DEBUG

    def message(self) -> str:
        return "Suppressed the run-out blip; playback resumed"


@dataclass(frozen=True)
class RunOutConfirmed(Record):
    kind = "runout.confirmed"
    level = logging.DEBUG

    def message(self) -> str:
        return "Run-out persisted; announcing it"


# -- identification -----------------------------------------------------------


@dataclass(frozen=True)
class IdentifyScheduled(Record):
    kind = "identify.scheduled"
    level = logging.DEBUG
    reason: str
    delay_s: float

    def message(self) -> str:
        return "Scheduled an identification" + detail(
            reason=self.reason, delay_s=f"{self.delay_s:.1f}"
        )


@dataclass(frozen=True)
class IdentifyDeferred(Record):
    kind = "identify.deferred"
    level = logging.DEBUG
    deferrals: int
    delay_s: float

    def message(self) -> str:
        return "Deferred the identification until the ring refills" + detail(
            deferrals=self.deferrals, delay_s=f"{self.delay_s:.1f}"
        )


@dataclass(frozen=True)
class IdentifyCoolingOff(Record):
    kind = "identify.cooling_off"
    level = logging.DEBUG
    remaining_s: float

    def message(self) -> str:
        return (
            "Waiting out the identifier's cool-off; the attempt is not spent"
            + detail(remaining_s=f"{self.remaining_s:.1f}")
        )


@dataclass(frozen=True)
class IdentifyRequest(Record):
    """The clip handed to the identifier, located in the recorded audio.

    ``clip_start_t``/``clip_end_t`` are journal time, so the exact audio it
    was given can be cut back out of the WAV.
    """

    kind = "identify.request"
    level = logging.DEBUG
    attempt: int
    seconds: float
    clip_start_t: float
    clip_end_t: float
    bytes: int

    def message(self) -> str:
        return "Sending a clip to the identifier" + detail(
            attempt=self.attempt, seconds=f"{self.seconds:.1f}", bytes=self.bytes
        )


@dataclass(frozen=True)
class IdentifyResponse(Record):
    kind = "identify.response"
    level = logging.DEBUG
    matched: bool
    latency_ms: int
    raw: dict[str, Any] | None = None

    def message(self) -> str:
        return "The identifier responded" + detail(
            matched=_flag(self.matched), latency_ms=self.latency_ms
        )


@dataclass(frozen=True)
class IdentifyNoMatch(Record):
    kind = "identify.no_match"
    attempt: int

    def message(self) -> str:
        return "No fingerprint match" + detail(attempt=self.attempt)


@dataclass(frozen=True)
class IdentifyBelowMinScore(Record):
    """A guess held back by the score bar.

    Journaled with the guess itself: a correct one argues for a lower bar, a
    wrong one means the bar is working and the pressing is at fault.
    """

    kind = "identify.below_min_score"
    artist: str
    title: str
    score: float
    min_score: float
    in_collection: bool

    def message(self) -> str:
        return (
            "Match below the score bar: "
            + _release(self.artist, self.title)
            + detail(
                score=self.score,
                min_score=self.min_score,
                in_collection=_flag(self.in_collection),
            )
        )


@dataclass(frozen=True)
class IdentifyNoCollectionMatch(Record):
    kind = "identify.no_collection_match"
    artist: str
    title: str
    score: float | None = None

    def message(self) -> str:
        return (
            "No collection match: "
            + _release(self.artist, self.title)
            + detail(score=self.score)
        )


@dataclass(frozen=True)
class IdentifyRejectedUnreachable(Record):
    kind = "identify.rejected_unreachable"
    score: float
    matched: str
    playhead: str

    def message(self) -> str:
        return "Weak match is not reachable from the playhead; rejected" + detail(
            score=self.score, matched=self.matched, playhead=self.playhead
        )


@dataclass(frozen=True)
class IdentifyAcceptedLowScore(Record):
    kind = "identify.accepted_low_score"
    score: float
    position: str

    def message(self) -> str:
        return "Weak match accepted; the release is in the collection" + detail(
            score=self.score, position=self.position
        )


@dataclass(frozen=True)
class IdentifyAccepted(Record):
    kind = "identify.accepted"
    release_id: int
    artist: str
    position: str
    title: str
    score: float | None = None
    play_offset_ms: int | None = None

    def message(self) -> str:
        return (
            f"Identified {self.artist} — {track_label(self.position, self.title)}"
            + detail(score=self.score, play_offset_ms=self.play_offset_ms)
        )


@dataclass(frozen=True)
class IdentifyGaveUp(Record):
    kind = "identify.gave_up"
    level = logging.WARNING
    attempts: int

    def message(self) -> str:
        return "Giving up on identification" + detail(attempts=self.attempts)


@dataclass(frozen=True)
class IdentifyRefused(Record):
    kind = "identify.refused"
    level = logging.WARNING
    code: int
    detail: str
    cool_off_s: float

    def message(self) -> str:
        return "The identifier refused the request; pausing identification" + detail(
            code=self.code, detail=self.detail, cool_off_s=f"{self.cool_off_s:.0f}"
        )


# -- tracker and durations ----------------------------------------------------


@dataclass(frozen=True)
class TrackerSeeded(Record):
    """Where the playhead was placed, and what its duration is worth.

    ``duration_source`` decides whether the verify bands, the near-end gap
    rule and the overrun check are armed at all, and which of them may
    advance the playhead locally.
    """

    kind = "tracker.seeded"
    level = logging.DEBUG
    release_id: int
    position: str
    title: str
    started_at: float
    duration_ms: int | None
    duration_source: str  # tracklist | fingerprint | none

    def message(self) -> str:
        seeded = track_label(self.position, self.title)
        return f"Seeded the playhead at {seeded}" + detail(
            duration_ms=self.duration_ms, duration_source=self.duration_source
        )


@dataclass(frozen=True)
class TrackerResume(Record):
    kind = "tracker.resume"
    level = logging.DEBUG
    result: str
    playhead_ms: int
    duration_ms: int | None

    def message(self) -> str:
        return "Judged the resume" + detail(
            result=self.result,
            playhead_ms=self.playhead_ms,
            duration_ms=self.duration_ms,
        )


@dataclass(frozen=True)
class TrackerOverrun(Record):
    kind = "tracker.overrun"
    position: str
    title: str
    playhead_ms: int
    duration_ms: int
    grace_s: float

    def message(self) -> str:
        return (
            f"{track_label(self.position, self.title)} overran its expected duration "
            "with no gap; re-identifying"
            + detail(
                playhead_ms=self.playhead_ms,
                duration_ms=self.duration_ms,
                grace_s=f"{self.grace_s:.1f}",
            )
        )


@dataclass(frozen=True)
class TrackerReset(Record):
    kind = "tracker.reset"
    level = logging.DEBUG

    def message(self) -> str:
        return "Reset the playhead"


@dataclass(frozen=True)
class DurationObserved(Record):
    kind = "duration.observed"
    level = logging.DEBUG
    release_id: int
    position: str
    observed_ms: int

    def message(self) -> str:
        return "Observed a track duration" + detail(
            position=self.position, observed_ms=self.observed_ms
        )


@dataclass(frozen=True)
class DurationCacheUnwritable(Record):
    kind = "duration.cache_unwritable"
    level = logging.WARNING
    path: str
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Cannot write the durations cache; durations are session-only" + detail(
            path=self.path, error=self.error
        )


@dataclass(frozen=True)
class DurationCacheWritable(Record):
    kind = "duration.cache_writable"
    path: str

    def message(self) -> str:
        return "Writing the durations cache again" + detail(path=self.path)


# -- collection ---------------------------------------------------------------


@dataclass(frozen=True)
class CollectionRelease(Record):
    """The tracklist in force for a release that has started playing.

    Which tracklist was in force decides the whole timing model, and a
    Discogs edit or an observed-duration overlay changes it under sessions
    that otherwise look alike. It is also everything a fixture needs to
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

    @classmethod
    def of(cls, release: Release) -> CollectionRelease:
        return cls(
            discogs_id=release.discogs_id,
            artist=release.artist,
            title=release.title,
            tracklist=tuple(
                {
                    "position": track.position,
                    "side": track.side,
                    "index": track.index,
                    "title": track.title,
                    "duration_ms": track.duration_ms,
                }
                for track in release.tracks
            ),
            cover_image=release.cover_image,
        )

    @staticmethod
    def release(entry: dict[str, Any]) -> Release:
        """The release a journaled ``collection.release`` line describes.

        The inverse of :meth:`of`, kept beside it so a field added to one
        cannot be forgotten in the other.
        """
        return Release(
            discogs_id=entry["discogs_id"],
            title=entry["title"],
            artist=entry["artist"],
            tracks=tuple(
                Track(**track) for track in cast("list[Any]", entry["tracklist"])
            ),
            cover_image=entry.get("cover_image"),
        )

    def message(self) -> str:
        return (
            "Release in play: "
            + _release(self.artist, self.title)
            + detail(discogs_id=self.discogs_id, tracks=len(self.tracklist))
        )


@dataclass(frozen=True)
class CollectionRefreshRequested(Record):
    kind = "collection.refresh_requested"
    signum: int

    def message(self) -> str:
        return "Received a signal; refreshing the collection" + detail(
            signum=self.signum
        )


@dataclass(frozen=True)
class CollectionRefreshed(Record):
    kind = "collection.refreshed"
    releases: int

    def message(self) -> str:
        return "Refreshed the Discogs collection" + detail(releases=self.releases)


@dataclass(frozen=True)
class CollectionRefreshFailed(Record):
    kind = "collection.refresh_failed"
    level = logging.WARNING
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Collection refresh failed; keeping the current one" + detail(
            error=self.error
        )


@dataclass(frozen=True)
class CollectionAdditions(Record):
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
class CollectionNoAdditions(Record):
    kind = "collection.no_additions"

    def message(self) -> str:
        return "No new releases in the Discogs collection"


@dataclass(frozen=True)
class CollectionAdditionsFailed(Record):
    kind = "collection.additions_failed"
    level = logging.WARNING
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Collection additions fetch failed" + detail(error=self.error)


@dataclass(frozen=True)
class CollectionAwaitingNew(Record):
    kind = "collection.awaiting_new"
    artist: str
    title: str

    def message(self) -> str:
        return (
            "Holding an unrecognized identification while the collection "
            "re-fetches: " + _release(self.artist, self.title)
        )


@dataclass(frozen=True)
class CollectionCacheUnwritable(Record):
    kind = "collection.cache_unwritable"
    level = logging.WARNING
    path: str
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Cannot write the collection cache; it will be re-fetched" + detail(
            path=self.path, error=self.error
        )


@dataclass(frozen=True)
class CollectionCacheStale(Record):
    kind = "collection.cache_stale"
    level = logging.WARNING
    releases: int
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Discogs fetch failed; falling back to the expired cache" + detail(
            releases=self.releases, error=self.error
        )


# -- output -------------------------------------------------------------------


@dataclass(frozen=True)
class EventDispatched(Record):
    """What the sinks received, as against the machine's raw transition.

    The two differ whenever a gap or run-out is held, which is most of the
    interesting cases, so both are journaled.
    """

    kind = "event.dispatched"
    event: str
    at: str
    now_playing: dict[str, Any] | None = None

    def message(self) -> str:
        line = f"Event {self.event}"
        if self.now_playing is None:
            return line
        return (
            line
            + ": "
            + track_label(
                self.now_playing["track_position"], self.now_playing["track_title"]
            )
        )


@dataclass(frozen=True)
class SinkFailed(Record):
    kind = "sink.failed"
    level = logging.ERROR
    sink: str
    phase: str  # start | handle | stop
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "Event sink failed" + detail(
            sink=self.sink, phase=self.phase, error=self.error
        )


@dataclass(frozen=True)
class WebhookPosted(Record):
    kind = "webhook.posted"
    level = logging.DEBUG
    event: str
    attempt: int

    def message(self) -> str:
        return "Delivered the webhook" + detail(event=self.event, attempt=self.attempt)


@dataclass(frozen=True)
class WebhookDropped(Record):
    kind = "webhook.dropped"
    level = logging.WARNING
    event: str
    attempts: int

    def message(self) -> str:
        return "Dropping the webhook after failed attempts" + detail(
            event=self.event, attempts=self.attempts
        )


@dataclass(frozen=True)
class EinkUnavailable(Record):
    kind = "eink.unavailable"
    level = logging.WARNING
    driver: str

    def message(self) -> str:
        return "e-ink driver unavailable; display disabled" + detail(driver=self.driver)


@dataclass(frozen=True)
class EinkUnshapedText(Record):
    kind = "eink.unshaped_text"
    level = logging.WARNING

    def message(self) -> str:
        return "Text shaping unavailable; the panel sets type unkerned" + detail(
            library="fribidi"
        )


@dataclass(frozen=True)
class EinkRenderFailed(Record):
    kind = "eink.render_failed"
    level = logging.ERROR
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "e-ink render failed" + detail(error=self.error)


@dataclass(frozen=True)
class EinkPanelFailed(Record):
    kind = "eink.panel_failed"
    level = logging.ERROR
    action: str
    error: str
    traceback: str | None = None

    def message(self) -> str:
        return "e-ink panel command failed" + detail(
            action=self.action, error=self.error
        )


@dataclass(frozen=True)
class EinkCloseSkipped(Record):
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
class EinkCsUnparkable(Record):
    kind = "eink.cs_unparkable"
    level = logging.DEBUG

    def message(self) -> str:
        return "Cannot park the e-ink chip select; the panel may gray when idle"


@dataclass(frozen=True)
class ServiceNotifyFailed(Record):
    kind = "service.notify_failed"
    level = logging.DEBUG
    error: str

    def message(self) -> str:
        return "Could not notify the service manager" + detail(error=self.error)
