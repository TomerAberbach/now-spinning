"""Gap webhook suppression: spurious gaps are silent, real gaps are emitted."""

import json
from pathlib import Path

import numpy as np

from record_keeper import journal
from record_keeper.audio import Pcm
from record_keeper.catalog.collection import InMemoryCollection, Match
from record_keeper.catalog.durations import DurationCache
from record_keeper.catalog.release import Release, Track
from record_keeper.config import Config
from record_keeper.events.album import Album
from record_keeper.events.playback import (
    NowPlayingSnapshot,
    PlaybackEvent,
    TrackIdentified,
)
from record_keeper.events.tracker import NowPlaying
from record_keeper.events.turntable import State, Transition
from record_keeper.identify.identification import Identification
from record_keeper.identify.scheduler import Pending
from record_keeper.notify.sinks import EventDispatcher

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", side="A", index=1, title="One", duration_ms=200_000),
        Track(position="A2", side="A", index=2, title="Two", duration_ms=200_000),
    ),
)
IDENT = Identification(
    title="One",
    artist="Artist",
    album="Album",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    score=90,
)


class FakeSink:
    """Captures dispatched events as (type, now_playing) pairs."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, NowPlayingSnapshot | None]] = []

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def handle(
        self, event: PlaybackEvent, previous: PlaybackEvent | None
    ) -> None:
        now_playing = event.now_playing if isinstance(event, TrackIdentified) else None
        self.sent.append((event.type, now_playing))


def dispatcher_with_sink() -> tuple[EventDispatcher, FakeSink]:
    sink = FakeSink()
    return EventDispatcher([sink]), sink


def payload(sink: FakeSink, index: int) -> NowPlayingSnapshot:
    """The now_playing of the event the sink captured at ``index``."""
    now_playing = sink.sent[index][1]
    assert now_playing is not None
    return now_playing


def fake_identifier(album: Album) -> "_FakeIdentifier":
    """The stub identifier the album was built with."""
    identifier = album._identify._identifier
    assert isinstance(identifier, _FakeIdentifier)
    return identifier


def fake_collection(album: Album) -> "_FakeCollection":
    """The stub collection the album was built with."""
    collection = album._collection
    assert isinstance(collection, _FakeCollection)
    return collection


def tracked(album: Album) -> NowPlaying:
    """Where the album's playhead is."""
    now_playing = album._tracker.now_playing
    assert now_playing is not None
    return now_playing


def pending(album: Album) -> Pending:
    """The identification the album has scheduled."""
    assert album._identify.pending is not None
    return album._identify.pending


def seeded_album() -> tuple[Album, FakeSink]:
    events, notifier = dispatcher_with_sink()
    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(None),
        identifier=_FakeIdentifier(None),
        events=events,
    )
    album._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    _already_playing(album)
    return album, notifier


def _already_playing(album: Album) -> None:
    """Put the album where a seeded tracker implies it is: mid-track.

    A live session reaches here through the transitions that open a side and
    a track, which is what tells an ending it has something to end. These
    tests start from the middle, so they have to say so.
    """
    album._playing = True
    album._track_open = True


async def gap_at(album: Album, now: float) -> None:
    await album._handle(Transition.now(State.PLAYING, State.SILENCE), now)


async def resume_at(album: Album, now: float) -> None:
    await album._handle(Transition.now(State.SILENCE, State.PLAYING), now)


async def test_spurious_gap_within_track_emits_nothing() -> None:
    album, notifier = seeded_album()

    # Quiet passage early in the track: gap + resume well before 50% played.
    await gap_at(album, now=10.0)
    await resume_at(album, now=15.0)

    assert notifier.sent == []
    assert tracked(album).track.index == 1


async def test_ambiguous_resume_is_suppressed_and_verified_by_identifying() -> None:
    album, notifier = seeded_album()

    # Resume in the ambiguous band (50-95% of expected duration): could be a
    # quiet tail or the next track. Nothing is emitted; an identification arbitrates.
    await gap_at(album, now=145.0)
    await resume_at(album, now=150.0)

    assert notifier.sent == []
    assert tracked(album).track.index == 1  # not advanced
    assert album._identify.pending is not None  # verification scheduled


async def test_real_gap_advancing_track_emits_gap_then_playing() -> None:
    album, notifier = seeded_album()

    # Resume past the track's expected end: a genuine track boundary.
    await gap_at(album, now=201.0)
    await resume_at(album, now=205.0)

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert payload(notifier, 2).track_title == "Two"


def test_overrun_with_no_gap_triggers_one_reidentify() -> None:
    album, _ = seeded_album()
    album._machine.state = State.PLAYING

    # Track 1 is 200s; playhead far past it with no gap seen.
    album._check_overrun(now=215.0)

    assert pending(album).due == 215.0

    # A long outro must not retrigger for the same track.
    album._identify.forget()  # as if the attempt gave up
    album._check_overrun(now=230.0)

    assert album._identify.pending is None


def test_no_overrun_before_expected_end_plus_grace() -> None:
    album, _ = seeded_album()
    album._machine.state = State.PLAYING

    album._check_overrun(now=205.0)  # within the 10s grace

    assert album._identify.pending is None


async def test_gap_escalating_to_stopped_emits_gap_first() -> None:
    album, notifier = seeded_album()

    await gap_at(album, now=10.0)
    await album._handle(Transition.now(State.SILENCE, State.STOPPED), 18.0)

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "playback_ended"]


# -- score gating with the collection as a prior -------------------------------


class _FakeSource:
    """An AudioSource whose frames only have to exist."""

    sample_rate = 8_000
    channels = 1
    overruns = 0
    finished = False
    stalled = False

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((max(1, frames), self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((int(self.sample_rate * seconds), 1), dtype=np.int16)


class _FakeIdentifier:
    cool_off_remaining_s = 0

    def __init__(self, ident: Identification | None):
        self._ident = ident

    async def identify(self, wav: bytes, /) -> Identification | None:
        return self._ident


async def identify_once(album: Album, now: float = 0.0, *, attempt: int = 0) -> bool:
    """Run one identification end to end; returns whether it was accepted.

    Production splits this across two steps — the clip goes out in one and
    the answer lands in a later one — so a test that wants a whole
    identification has to drive both halves.
    """
    epoch = album._epoch
    await album._identify.submit(
        now,
        prefer=album._preferred_context(),
        attempt=attempt,
        epoch=album._epoch,
    )
    await settle(album)
    await album._apply_identify(now)
    return album._epoch != epoch


async def settle(album: Album) -> None:
    """Wait for an identification already on its way, if there is one."""
    import asyncio

    flight = album._identify._in_flight
    if flight is not None:
        await asyncio.gather(flight.task, return_exceptions=True)


async def poll_identify(album: Album, now: float) -> None:
    """Poll for a due identification and let its answer land."""
    await album._apply_identify(now)
    await album._poll_identify(now)
    await settle(album)
    await album._apply_identify(now)


class _FakeCollection(InMemoryCollection):
    """A collection that answers every query with the one match it was given.

    TimedCollection cannot stand in for this: it matches against the releases
    it holds, while these tests need an answer fixed regardless of the ident.
    So an observed duration is written straight through to the cache, and the
    off-loop write is covered where it lives, in test_durations.py.
    """

    def __init__(self, match: Match | None, durations: DurationCache | None = None):
        super().__init__([])
        self._match = match
        self._durations = durations
        self.requests = 0
        self._accepts_requests = True
        self._generation = 0

    @property
    def generation(self) -> int:
        return self._generation

    def match(
        self,
        ident: Identification,
        threshold: float,
        *,
        prefer: tuple[int, int] | None = None,
    ) -> Match | None:
        return self._match

    def request_additions(self) -> bool:
        self.requests += 1
        return self._accepts_requests

    def observe_duration(
        self, release_id: int, position: str, observed_ms: int
    ) -> None:
        if self._durations is not None:
            self._durations.record(release_id, position, observed_ms)


async def _identify_with(score: float, in_collection: bool) -> bool:
    from dataclasses import replace

    match = (
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9)
        if in_collection
        else None
    )
    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(match),
        identifier=_FakeIdentifier(replace(IDENT, score=score)),
        events=EventDispatcher([FakeSink()]),
    )
    return await identify_once(album, 0.0)


async def test_low_score_accepted_when_release_is_in_the_collection() -> None:
    # Real sessions: correct collection-confirmed guesses at 31 and 40.
    assert await _identify_with(score=31, in_collection=True)


async def test_low_score_rejected_without_a_collection_match() -> None:
    assert not await _identify_with(score=42, in_collection=False)


async def test_score_below_collection_bar_rejected_even_with_a_match() -> None:
    assert not await _identify_with(score=20, in_collection=True)


async def test_confident_score_still_accepted() -> None:
    assert await _identify_with(score=90, in_collection=True)


# -- a weak match must land where the needle could have got to -----------------

# Four tracks, so a match can miss the playhead in either direction.
_SUITE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=tuple(
        Track(position=f"A{i}", side="A", index=i, title=f"T{i}", duration_ms=200_000)
        for i in range(1, 5)
    ),
)
# Below min_score (50) but above min_score_in_collection (25): the band
# where owning the record is what carries the match.
_WEAK = 31


async def _identify_landing_on(
    index: int, *, score: float, playhead: int | None = None
) -> bool:
    """Identify onto track ``index`` with the playhead sitting on ``playhead``."""
    from dataclasses import replace

    def _match(i: int) -> Match:
        return Match(release=_SUITE, track=_SUITE.tracks[i - 1], score=0.9)

    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(_match(index)),
        identifier=_FakeIdentifier(replace(IDENT, score=score)),
        events=EventDispatcher([FakeSink()]),
    )
    if playhead is not None:
        album._tracker.seed(_match(playhead), IDENT, now=0.0)
    return await identify_once(album, 0.0)


async def test_weak_match_on_the_tracked_track_is_accepted() -> None:
    assert await _identify_landing_on(2, score=_WEAK, playhead=2)


async def test_weak_match_on_the_next_track_is_accepted() -> None:
    assert await _identify_landing_on(3, score=_WEAK, playhead=2)


async def test_weak_match_jumping_backwards_loses_to_the_playhead() -> None:
    # The needle cannot have gone from track 4 back to track 2 unaided; on a
    # record of variations a weak fingerprint matches the wrong track easily.
    assert not await _identify_landing_on(2, score=_WEAK, playhead=4)


async def test_weak_match_skipping_a_track_loses_to_the_playhead() -> None:
    assert not await _identify_landing_on(4, score=_WEAK, playhead=2)


async def test_confident_match_may_land_anywhere() -> None:
    # A lift and re-drop mid-side; only weak matches defer to the playhead.
    assert await _identify_landing_on(2, score=90, playhead=4)


async def test_weak_match_is_unconstrained_before_anything_is_tracked() -> None:
    assert await _identify_landing_on(4, score=_WEAK, playhead=None)


async def test_rejected_weak_match_leaves_the_playhead_alone() -> None:
    from dataclasses import replace

    def _match(i: int) -> Match:
        return Match(release=_SUITE, track=_SUITE.tracks[i - 1], score=0.9)

    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(_match(2)),
        identifier=_FakeIdentifier(replace(IDENT, score=_WEAK)),
        events=EventDispatcher([FakeSink()]),
    )
    album._tracker.seed(_match(4), IDENT, now=0.0)

    assert not await identify_once(album, 0.0)
    assert tracked(album).track.position == "A4"


def _strip_durations(album: Album) -> None:
    from dataclasses import replace as dc_replace

    release = dc_replace(
        RELEASE, tracks=tuple(dc_replace(t, duration_ms=None) for t in RELEASE.tracks)
    )
    ident = replace_ident_duration_none()
    album._tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), ident, now=0.0
    )


def replace_ident_duration_none():
    from dataclasses import replace as dc_replace

    return dc_replace(IDENT, duration_ms=None)


async def test_verified_same_guard_skipped_without_a_timing_model() -> None:
    # With no durations every resume is VERIFY; a stale verified-same must
    # not suppress identification forever (it swallowed half a side on Marbled).
    album, _ = seeded_album()
    _strip_durations(album)
    album._verified_same = album._context_key()

    await gap_at(album, now=100.0)
    await resume_at(album, now=104.0)

    assert album._identify.pending is not None


async def test_advance_into_durationless_track_spends_its_identify() -> None:
    from dataclasses import replace as dc_replace

    # Track One has a duration (so the resume advances confidently) but
    # track Two has none: the advance must schedule the one identify that
    # seeds the identified duration.
    release = dc_replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], dc_replace(RELEASE.tracks[1], duration_ms=None)),
    )
    album, notifier = seeded_album()
    album._tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), IDENT, now=0.0
    )

    await gap_at(album, now=199.0)
    await resume_at(album, now=203.0)

    assert tracked(album).track.position == "A2"
    assert album._identify.pending is not None
    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "track_started", "track_identified"]


class _RecordingSource(_FakeSource):
    def __init__(self) -> None:
        self.requested: list[float] = []

    def read_seconds(self, seconds: float) -> Pcm:
        self.requested.append(seconds)
        return super().read_seconds(seconds)


def failing_album(source: _FakeSource | None = None) -> Album:
    return Album(
        Config(),
        source=source or _RecordingSource(),
        collection=_FakeCollection(None),
        identifier=_FakeIdentifier(None),  # every attempt fails
        events=EventDispatcher([FakeSink()]),
    )


async def test_identify_retries_back_off_and_send_longer_samples() -> None:
    source = _RecordingSource()
    album = failing_album(source)
    album._machine.state = State.PLAYING
    album._identify.schedule(0.0, "needle_down")  # due at sample_s = 12

    attempted: list[float] = []
    while (scheduled := album._identify.pending) is not None:
        attempted.append(scheduled.due)
        await poll_identify(album, attempted[-1])

    # Spacing grows off sample_s, capped, spanning a whole track rather than
    # only its first minute.
    assert attempted == [12.0, 30.0, 54.0, 84.0, 120.0, 162.0]
    # First attempt samples sample_s; retries send the whole ring.
    assert source.requested == [12.0] + [20.0] * 5


async def test_retry_spacing_stops_growing_at_the_cap() -> None:
    album = failing_album()
    album._config.identify.identify_max_attempts = 12
    album._machine.state = State.PLAYING
    album._identify.schedule(0.0, "needle_down")

    gaps: list[float] = []
    while (scheduled := album._identify.pending) is not None:
        due = scheduled.due
        await poll_identify(album, due)
        following = album._identify.pending
        if following is not None:
            gaps.append(following.due - due)

    assert max(gaps) == 45.0  # _IDENTIFY_RETRY_MAX_S
    assert gaps[-1] == 45.0


async def test_resume_defers_an_identification_that_came_due_during_the_gap() -> None:
    album = failing_album()
    album._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    album._identify.schedule(0.0, "needle_down")  # due at 12

    await gap_at(album, now=5.0)
    await resume_at(album, now=40.0)

    # Firing at the resume would clip the 35 s of silence the ring now holds.
    assert pending(album).due == 40.0 + 12.0


async def test_flapping_quiet_cannot_keep_re_spending_the_identify_budget() -> None:
    album = failing_album()
    album._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    album._machine.state = State.PLAYING
    album._identify.schedule(0.0, "needle_down")

    # Each flap drops a clip already on the network and re-schedules against
    # post-gap audio. The call was still made, so the budget has to shrink.
    calls = 0
    while album._identify.pending is not None and calls < 20:
        now = pending(album).due
        await album._poll_identify(now)
        calls += 1
        await gap_at(album, now=now + 1.0)
        await resume_at(album, now=now + 2.0)

    assert calls == album._config.identify.identify_max_attempts


async def test_an_identification_that_errored_before_being_dropped_is_journaled(
    tmp_path: Path,
) -> None:
    class _BrokenIdentifier:
        cool_off_remaining_s = 0

        async def identify(self, wav: bytes, /) -> Identification | None:
            raise RuntimeError("boom")

    journal.configure().rotate(tmp_path / "session.jsonl")
    album = failing_album()
    album._identify._identifier = _BrokenIdentifier()
    await album._identify.submit(0.0, prefer=None, epoch=album._epoch)
    await settle(album)

    album._identify.cancel("gap")

    journal.close()
    failures = [
        json.loads(line)
        for line in (tmp_path / "session.jsonl").read_text().splitlines()
        if json.loads(line)["kind"] == "work.failed"
    ]
    # Cancelling a task that already returned never reads its exception, so
    # without this the only trace is asyncio's own warning at collection.
    assert [f["work"] for f in failures] == ["identify"]


async def test_repeated_flapping_stops_deferring_the_identification() -> None:
    album = failing_album()
    album._machine.state = State.PLAYING
    album._identify.schedule(0.0, "needle_down")

    for start in (5.0, 25.0, 45.0, 65.0, 85.0):
        await gap_at(album, now=start)
        await resume_at(album, now=start + 10.0)

    # Deferred three times, then left alone: a quiet track must not postpone
    # its identification for the whole side.
    assert pending(album).deferrals == 3
    assert pending(album).due == 75.0 + 12.0  # the third resume


# -- gaps held before any identification ---------------------------------------


def unseeded_album(
    ident: Identification | None,
    match_track: Track = RELEASE.tracks[0],
    durations: DurationCache | None = None,
) -> tuple[Album, FakeSink]:
    events, notifier = dispatcher_with_sink()
    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(
            Match(release=RELEASE, track=match_track, score=0.9), durations
        ),
        identifier=_FakeIdentifier(ident),
        events=events,
    )
    album._machine.state = State.PLAYING
    _already_playing(album)
    return album, notifier


async def test_a_slow_answer_anchors_the_track_where_the_clip_was_taken() -> None:
    """The round trip must not push the track's start later by its own length.

    The play offset is measured against the clip that was sent, so the only
    moment it can be subtracted from is the moment that clip was captured.
    Subtracting it from the moment the answer arrived instead would slide
    every start later by the whole round trip — and with it the playhead,
    the end-of-side signal, the overrun check, and every observed duration.
    """
    from dataclasses import replace

    captured_at, round_trip_s = 40.0, 9.0
    album, _ = unseeded_album(replace(IDENT, play_offset_ms=30_000))

    await album._identify.submit(captured_at, prefer=None, epoch=album._epoch)
    await settle(album)
    # The answer lands nine seconds of loop later, as a real one would.
    await album._apply_identify(captured_at + round_trip_s)

    assert tracked(album).started_at == captured_at - 30.0


async def test_contextless_gap_dropped_when_identified_track_predates_it() -> None:
    from dataclasses import replace

    # The play offset puts the track's start before the gap began: the gap
    # was a quiet passage, so only the context update goes out.
    ident = replace(IDENT, play_offset_ms=27_000)
    album, notifier = unseeded_album(ident)

    await gap_at(album, now=27.0)
    await resume_at(album, now=37.0)
    await poll_identify(album, 50.0)  # seeds started_at = 50 - 27 = 23

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_identified"]
    assert payload(notifier, 0).track_title == "One"


async def test_contextless_gap_emitted_when_identified_track_starts_after_it() -> None:
    from dataclasses import replace

    # The identified track started around the resume: the gap was real.
    ident = replace(IDENT, play_offset_ms=12_000)
    album, notifier = unseeded_album(ident)

    await gap_at(album, now=27.0)
    await resume_at(album, now=37.0)
    await poll_identify(album, 50.0)  # seeds started_at = 50 - 12 = 38

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert payload(notifier, 2).track_title == "One"


async def test_contextless_gap_flushed_when_arbitration_runs_out_of_patience() -> None:
    album, notifier = unseeded_album(None)  # every attempt fails

    await gap_at(album, now=27.0)
    await resume_at(album, now=37.0)  # identify due at 49
    await poll_identify(album, 49.0)
    await poll_identify(album, 67.0)
    await poll_identify(album, 91.0)  # third attempt: stop withholding

    states = [kind for kind, _ in notifier.sent]
    # Nothing ever named the track, so the start goes out unaccompanied;
    # the panel waits out its grace and says so.
    assert states == ["track_ended", "track_started"]
    # Identification carries on with the rest of its budget.
    assert album._identify.pending is not None


async def test_seeded_boundary_gap_dropped_when_the_same_track_is_confirmed() -> None:
    # The identification seeded the duration, so a resume past its expected end can't be
    # trusted to advance locally, even after a prior same-track verify.
    # The fingerprint confirms the same track: a wrong-edit duration, not
    # a boundary, so nothing goes out.
    album, notifier = unseeded_album(IDENT)
    album._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    tracked(album).duration_seeded = True
    album._verified_same = album._context_key()

    await gap_at(album, now=201.0)
    await resume_at(album, now=205.0)
    await poll_identify(album, 217.0)

    assert notifier.sent == []
    assert tracked(album).track.index == 1


async def test_seeded_boundary_gap_emitted_when_the_next_track_is_found() -> None:
    album, notifier = unseeded_album(IDENT, match_track=RELEASE.tracks[1])
    album._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    tracked(album).duration_seeded = True

    await gap_at(album, now=201.0)
    await resume_at(album, now=205.0)
    await poll_identify(album, 217.0)

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert payload(notifier, 2).track_title == "Two"


async def test_spurious_gap_resumes_the_paused_identify_with_its_budget() -> None:
    album, _ = seeded_album()
    album._identify.schedule(0.0, "needle_down")
    pending(album).attempts = 1

    # A quiet passage misread as a gap pauses the identification; the
    # same-track resume restarts it against post-gap audio.
    await gap_at(album, now=10.0)
    await resume_at(album, now=15.0)

    assert pending(album).due == 15.0 + 12.0
    assert pending(album).attempts == 1


async def test_boundary_identification_records_observed_duration(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from record_keeper.catalog.durations import DurationCache

    cache = DurationCache(tmp_path / "durations.json")
    album, _ = unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    album._identify.schedule(0.0, "needle_down")
    await poll_identify(album, 12.0)  # seeds track One, started at 0

    # The next identification lands on track Two: One's span closes at the
    # boundary the identification anchors for Two.
    fake_identifier(album)._ident = replace(IDENT, title="Two", play_offset_ms=0)
    fake_collection(album)._match = Match(
        release=RELEASE, track=RELEASE.tracks[1], score=0.9
    )
    album._identify.schedule(205.0, "overrun", delay=0.0)
    await poll_identify(album, 205.0)

    assert cache.observed_ms(1, "A1") == 205_000


async def test_drifted_reseed_disqualifies_the_observation(tmp_path: Path) -> None:
    from dataclasses import replace

    from record_keeper.catalog.durations import DurationCache

    cache = DurationCache(tmp_path / "durations.json")
    album, _ = unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    album._identify.schedule(0.0, "needle_down")
    await poll_identify(album, 12.0)  # seeds track One, started at 0

    # A same-track re-seed whose offset moves the start anchor far (a capped
    # or wrong-edit offset): nothing this span measures can be believed.
    fake_identifier(album)._ident = replace(IDENT, play_offset_ms=10_000)
    album._identify.schedule(100.0, "overrun", delay=0.0)
    await poll_identify(album, 100.0)  # anchor would move to 90

    fake_identifier(album)._ident = replace(IDENT, title="Two", play_offset_ms=0)
    fake_collection(album)._match = Match(
        release=RELEASE, track=RELEASE.tracks[1], score=0.9
    )
    album._identify.schedule(205.0, "overrun", delay=0.0)
    await poll_identify(album, 205.0)

    assert cache.observed_ms(1, "A1") is None


async def test_run_out_blip_reverting_to_playing_emits_nothing() -> None:
    album, notifier = seeded_album()

    # A quiet fade can blip into run-out and right back: suppress both.
    await album._handle(Transition.now(State.PLAYING, State.RUN_OUT_GROOVE), 100.0)
    await album._handle(Transition.now(State.RUN_OUT_GROOVE, State.PLAYING), 105.0)

    assert notifier.sent == []


async def test_run_out_surviving_its_window_is_announced() -> None:
    album, notifier = seeded_album()

    await album._handle(Transition.now(State.PLAYING, State.RUN_OUT_GROOVE), 100.0)
    await album._poll_run_out(111.0)  # within the window: still held
    await album._poll_run_out(112.5)

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended"]


async def test_second_gap_while_holding_drops_the_resume_and_keeps_the_gap() -> None:
    album, notifier = unseeded_album(None)

    await gap_at(album, now=27.0)
    await resume_at(album, now=37.0)
    await gap_at(album, now=40.0)  # quiet again: one continuous gap
    await album._handle(Transition.now(State.SILENCE, State.STOPPED), 50.0)

    states = [kind for kind, _ in notifier.sent]
    assert states == ["track_ended", "playback_ended"]


class SilentSource:
    """A source whose audio is all silence; ``stalled`` is the test's lever."""

    sample_rate = 44100
    channels = 2
    finished = False
    overruns = 0

    def __init__(self, *, stalled: bool):
        self.stalled = stalled
        self.stopped = False

    def start(self):
        pass

    def stop(self):
        self.stopped = True

    def read_latest(self, frames: int) -> Pcm:
        return np.zeros((frames, self.channels), dtype=np.int16)

    def read_seconds(self, seconds: float) -> Pcm:
        return np.zeros((10, self.channels), dtype=np.int16)


# -- a record bought since startup ---------------------------------------------


class _GrowingCollection(_FakeCollection):
    """A collection with nothing in it until a refresh turns the record up."""

    def __init__(self, *, accepts_requests: bool = True):
        super().__init__(None)
        self._accepts_requests = accepts_requests

    def add(self, match: Match) -> None:
        """The record arrives, with nothing announcing it."""
        self._match = match

    def finds_the_record(self, match: Match) -> None:
        """A refresh pass turns the record up and says so."""
        self.add(match)
        self._generation += 1


class _CountingIdentifier(_FakeIdentifier):
    def __init__(self, ident: Identification | None):
        super().__init__(ident)
        self.calls = 0

    async def identify(self, wav: bytes, /) -> Identification | None:
        self.calls += 1
        return await super().identify(wav)


BOUGHT_TODAY = Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9)


def album_over(
    collection: InMemoryCollection, identifier: _FakeIdentifier
) -> tuple[Album, FakeSink]:
    events, notifier = dispatcher_with_sink()
    album = Album(
        Config(),
        source=_FakeSource(),
        collection=collection,
        identifier=identifier,
        events=events,
    )
    album._machine.state = State.PLAYING
    return album, notifier


async def test_unrecognized_record_asks_for_the_collections_new_additions() -> None:
    collection = _GrowingCollection()
    album, _ = album_over(collection, _CountingIdentifier(IDENT))

    identified = await identify_once(album, 0.0)

    assert not identified
    assert collection.requests == 1


async def test_a_record_the_refresh_turns_up_is_matched_without_identifying_again() -> (
    None
):
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENT)
    album, notifier = album_over(collection, identifier)
    await identify_once(album, 0.0)

    collection.finds_the_record(BOUGHT_TODAY)
    await album._poll_new_releases(now=5.0)

    assert tracked(album).track.title == "One"
    assert [kind for kind, _ in notifier.sent] == ["track_identified"]
    assert identifier.calls == 1


async def test_nothing_is_rematched_while_the_collection_is_unchanged() -> None:
    collection = _GrowingCollection()
    album, notifier = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(album, 0.0)

    collection.add(BOUGHT_TODAY)  # arrived, but no refresh announced it
    await album._poll_new_releases(now=5.0)

    assert album._tracker.now_playing is None
    assert notifier.sent == []


async def test_a_held_identification_is_dropped_once_playback_ends() -> None:
    collection = _GrowingCollection()
    album, notifier = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(album, 0.0)

    album._machine.state = State.IDLE
    collection.finds_the_record(BOUGHT_TODAY)
    await album._poll_new_releases(now=5.0)

    assert album._tracker.now_playing is None
    assert notifier.sent == []


async def test_a_refused_request_holds_no_identification_to_rematch() -> None:
    collection = _GrowingCollection(accepts_requests=False)
    album, notifier = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(album, 0.0)

    collection.finds_the_record(BOUGHT_TODAY)
    await album._poll_new_releases(now=5.0)

    assert album._tracker.now_playing is None
    assert notifier.sent == []


# -- an identifier cool-off -------------------------------------------------------


class _CoolingOffIdentifier(_FakeIdentifier):
    """A client sitting out a refusal: it makes no call and returns nothing."""

    def __init__(self, remaining_s: float):
        super().__init__(None)
        self.cool_off_remaining_s = remaining_s
        self.calls = 0

    async def identify(self, wav: bytes, /) -> Identification | None:
        self.calls += 1
        return None


def cooling_off_album(remaining_s: float) -> tuple[Album, _CoolingOffIdentifier]:
    identifier = _CoolingOffIdentifier(remaining_s)
    album = Album(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(None),
        identifier=identifier,
        events=EventDispatcher([FakeSink()]),
    )
    album._machine.state = State.PLAYING
    return album, identifier


async def test_a_cool_off_spends_no_identify_attempts() -> None:
    album, identifier = cooling_off_album(600.0)
    album._identify.schedule(0.0, "needle_down")

    for now in (12.0, 100.0, 400.0):
        await poll_identify(album, now)

    # The call was never made, so an attempt spent here would reach nothing
    # and leave the track unidentified once the cool-off lifts.
    assert identifier.calls == 0
    assert pending(album).attempts == 0


async def test_identification_resumes_when_the_cool_off_runs_out() -> None:
    album, identifier = cooling_off_album(60.0)
    album._identify.schedule(0.0, "needle_down")

    await poll_identify(album, 12.0)
    assert pending(album).due == 72.0  # the far side of it

    identifier.cool_off_remaining_s = 0
    await poll_identify(album, 72.0)

    assert identifier.calls == 1
    assert pending(album).attempts == 1
