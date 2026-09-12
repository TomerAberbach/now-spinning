import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from now_spinning import journal
from now_spinning.analyze.identify_scheduler import PendingIdentify
from now_spinning.analyze.playhead import NowPlaying, Playhead
from now_spinning.analyze.turntable import TurntableState
from now_spinning.audio.source import AudioSource
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.identify.identification import (
    Identification,
    IdentifyOutcome,
    Refused,
)
from now_spinning.journal.reader import of_kind
from now_spinning.playback import TrackEnded, TrackIdentified, TrackStarted
from tests import fakes
from tests.fakes import (
    AlbumSessionUnderTest,
    FakeCollection,
    FakeIdentifier,
    now_playing_of,
)

RELEASE = Release(
    discogs_id=1,
    title="AlbumSession",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
    ),
)
IDENT = Identification(
    title="One",
    artist="Artist",
    album="AlbumSession",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)


def tracked(t: AlbumSessionUnderTest) -> NowPlaying:
    now_playing = t.playhead.now_playing
    assert now_playing is not None
    return now_playing


def pending(t: AlbumSessionUnderTest) -> PendingIdentify:
    assert t.identify.pending is not None
    return t.identify.pending


def first_track_of(release: Release) -> Reading:
    return Reading(release=release, track=release.tracks[0], similarity=0.9)


async def seeded_album(
    *,
    release: Release = RELEASE,
    match: Reading | None = None,
    wall_clock: Callable[[], datetime] | None = None,
) -> AlbumSessionUnderTest:
    t = fakes.album(match=match, wall_clock=wall_clock)
    t.playhead.seed(Readings(first_track_of(release)), IDENT, now=0.0)
    await _already_playing(t)
    return t


async def _already_playing(t: AlbumSessionUnderTest) -> None:
    await transition_at(t, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0)
    await transition_at(t, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0)
    t.sink.sent.clear()
    t.sink.received.clear()
    t.identify.abandon("test setup")


async def transition_at(
    t: AlbumSessionUnderTest,
    before: TurntableState,
    after: TurntableState,
    *,
    now: float,
    music_since: float | None = None,
) -> None:
    t.machine.emit(before, after, music_since=music_since)
    await t.album.step(now)


async def gap_at(t: AlbumSessionUnderTest, now: float) -> None:
    await transition_at(t, TurntableState.PLAYING, TurntableState.SILENCE, now=now)


async def resume_at(
    t: AlbumSessionUnderTest, now: float, *, music_since: float | None = None
) -> None:
    await transition_at(
        t,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
        now=now,
        music_since=music_since,
    )


async def rematch_at(t: AlbumSessionUnderTest, now: float) -> None:
    await t.album.step(now)
    await t.held.wait_for_answer()
    await t.album.step(now)


async def test_spurious_gap_within_track_emits_nothing() -> None:
    t = await seeded_album()

    await gap_at(t, now=10.0)
    await resume_at(t, now=15.0)

    assert t.sink.sent == []
    assert tracked(t).track.index == 1


async def test_ambiguous_resume_is_suppressed_and_verified_by_identifying() -> None:
    t = await seeded_album()

    await gap_at(t, now=145.0)
    await resume_at(t, now=150.0)  # 75% in: inside the 0.5 to 0.95 band

    assert t.sink.sent == []
    assert tracked(t).track.index == 1
    assert t.identify.pending is not None


async def test_real_gap_advancing_track_emits_gap_then_playing() -> None:
    t = await seeded_album()

    await gap_at(t, now=201.0)
    await resume_at(t, now=205.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(t.sink, 2).track.title == "Two"


async def test_overrun_with_no_gap_triggers_one_reidentify() -> None:
    t = await seeded_album()

    await t.album.step(215.0)

    assert pending(t).due == 215.0

    t.identify.stop_asking()  # so a retrigger at 230 would show as pending
    await t.album.step(230.0)

    assert t.identify.pending is None


async def test_no_overrun_before_expected_end_plus_grace() -> None:
    t = await seeded_album()

    await t.album.step(205.0)  # 5 s over, under max_overrun_s (10)

    assert t.identify.pending is None


async def test_gap_escalating_to_stopped_emits_gap_first() -> None:
    t = await seeded_album()

    await gap_at(t, now=10.0)
    await transition_at(t, TurntableState.SILENCE, TurntableState.STOPPED, now=18.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "playback_ended"]


async def identify_once(t: AlbumSessionUnderTest, now: float = 0.0) -> bool:
    """Run one identification end to end. True where it was accepted."""
    generation = t.generation.value
    t.identify.schedule(now, "test", delay=0.0)
    await poll_identify(t, now)
    return t.generation.value != generation


async def settle(t: AlbumSessionUnderTest) -> None:
    await t.identify.wait_for_answer()


async def poll_identify(t: AlbumSessionUnderTest, now: float) -> None:
    await t.album.step(now)
    await settle(t)
    await t.album.step(now)


_SUITE = Release(
    discogs_id=1,
    title="AlbumSession",
    artist="Artist",
    tracks=tuple(
        Track(position=f"A{i}", index=i, title=f"T{i}", duration_ms=200_000)
        for i in range(1, 5)
    ),
)
# Above min_confidence_in_collection (25), below min_confidence (50)
_WEAK = 31


async def test_rejected_weak_match_leaves_the_playhead_alone() -> None:
    def _match(i: int) -> Reading:
        return Reading(release=_SUITE, track=_SUITE.tracks[i - 1], similarity=0.9)

    t = fakes.album(match=_match(2), ident=replace(IDENT, confidence=_WEAK))
    t.playhead.seed(Readings(_match(4)), IDENT, now=0.0)

    assert not await identify_once(t, 0.0)
    assert tracked(t).track.position == "A4"


def _strip_durations(t: AlbumSessionUnderTest) -> None:
    release = replace(
        RELEASE, tracks=tuple(replace(x, duration_ms=None) for x in RELEASE.tracks)
    )
    t.playhead.seed(
        Readings(Reading(release=release, track=release.tracks[0], similarity=0.9)),
        replace(IDENT, duration_ms=None),
        now=0.0,
    )


async def test_verified_same_guard_skipped_without_a_timing_model() -> None:
    t = await seeded_album()
    _strip_durations(t)
    t.playhead.mark_verified(t.playhead.context())

    await gap_at(t, now=100.0)
    await resume_at(t, now=104.0)

    assert t.identify.pending is not None


async def test_advance_into_durationless_track_spends_its_identify() -> None:
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    t = await seeded_album()
    t.playhead.seed(
        Readings(Reading(release=release, track=release.tracks[0], similarity=0.9)),
        IDENT,
        now=0.0,
    )

    await gap_at(t, now=199.0)
    await resume_at(t, now=203.0)

    assert tracked(t).track.position == "A2"
    assert t.identify.pending is not None
    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]


async def test_identified_duration_on_the_tracked_track_reaches_the_sinks() -> None:
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    t = fakes.album(
        match=Reading(release=release, track=release.tracks[1], similarity=0.9),
        ident=replace(IDENT, title="Two", duration_ms=180_000, play_offset_ms=12_000),
    )
    t.playhead.seed(
        Readings(Reading(release=release, track=release.tracks[0], similarity=0.9)),
        IDENT,
        now=0.0,
    )
    await _already_playing(t)
    await gap_at(t, now=199.0)
    await resume_at(t, now=203.0)
    t.sink.sent.clear()
    t.sink.received.clear()

    await poll_identify(t, now=215.0)

    assert [kind for kind, _ in t.sink.sent] == ["track_identified"]
    assert now_playing_of(t.sink, 0).track.duration_ms == 180_000
    event = t.sink.received[0]
    assert isinstance(event, TrackIdentified)
    assert not event.corrects


async def test_identification_confirming_a_timed_track_tells_the_sinks_nothing() -> (
    None
):
    match = Reading(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)
    t = fakes.album(match=match, ident=IDENT)
    t.playhead.seed(Readings(match), IDENT, now=0.0)
    await _already_playing(t)

    assert await identify_once(t, now=100.0)

    assert t.sink.sent == []


def failing_album(source: AudioSource | None = None) -> AlbumSessionUnderTest:
    return fakes.album(ident=None, source=source)


async def test_identify_retries_back_off_and_send_longer_samples() -> None:
    source = fakes.ClipLoggingSource()
    t = failing_album(source=source)
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    attempted: list[float] = []
    while (scheduled := t.identify.pending) is not None:
        attempted.append(scheduled.due)
        await poll_identify(t, attempted[-1])

    assert attempted == [12.0, 30.0, 54.0, 84.0, 120.0, 162.0]
    assert source.requested == [12.0] + [20.0] * 5


async def test_retry_spacing_stops_growing_at_the_cap() -> None:
    t = failing_album()
    t.config.identify.max_attempts = 12
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    gaps: list[float] = []
    while (scheduled := t.identify.pending) is not None:
        due = scheduled.due
        await poll_identify(t, due)
        following = t.identify.pending
        if following is not None:
            gaps.append(following.due - due)

    assert max(gaps) == 45.0
    assert gaps[-1] == 45.0


async def test_resume_defers_an_identification_that_came_due_during_the_gap() -> None:
    t = failing_album()
    t.playhead.seed(
        Readings(Reading(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)),
        IDENT,
        now=0.0,
    )
    t.identify.schedule(0.0, "needle_down")

    await gap_at(t, now=5.0)
    await resume_at(t, now=40.0)

    assert pending(t).due == 40.0 + 12.0


async def test_flapping_quiet_cannot_keep_re_spending_identify_attempts() -> None:
    t = failing_album()
    t.playhead.seed(
        Readings(Reading(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)),
        IDENT,
        now=0.0,
    )
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    calls = 0
    while t.identify.pending is not None and calls < 20:
        now = pending(t).due
        await t.album.step(now)
        calls += 1
        await gap_at(t, now=now + 1.0)
        await resume_at(t, now=now + 2.0)

    assert calls == t.config.identify.max_attempts


class _BrokenIdentifier(FakeIdentifier):
    def __init__(self) -> None:
        super().__init__(None)

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        raise RuntimeError("boom")


async def test_an_identification_that_errored_before_being_dropped_is_journaled(
    journal_file: Path,
) -> None:
    t = fakes.album(identifier=_BrokenIdentifier())
    await t.identify.submit(0.0, prefer=None)
    await settle(t)

    t.identify.interrupt("gap")

    journal.close()
    failures = [
        json.loads(line)
        for line in journal_file.read_text().splitlines()
        if json.loads(line)["kind"] == "work.failed"
    ]
    assert [f["work"] for f in failures] == ["identify"]


async def test_repeated_flapping_stops_deferring_the_identification() -> None:
    t = failing_album()
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    for start in (5.0, 25.0, 45.0, 65.0, 85.0):
        await gap_at(t, now=start)
        await resume_at(t, now=start + 10.0)

    assert pending(t).deferrals == 3
    assert pending(t).due == 75.0 + 12.0


async def unseeded_album(
    ident: Identification | None,
    match_track: Track = RELEASE.tracks[0],
    durations: DurationCache | None = None,
) -> AlbumSessionUnderTest:
    t = fakes.album(
        match=Reading(release=RELEASE, track=match_track, similarity=0.9),
        ident=ident,
        durations=durations,
    )
    await _already_playing(t)
    return t


async def test_a_slow_answer_anchors_the_track_where_the_clip_was_taken() -> None:
    captured_at, round_trip_s = 40.0, 9.0
    t = await unseeded_album(replace(IDENT, play_offset_ms=30_000))

    t.identify.schedule(captured_at, "test", delay=0.0)
    await t.album.step(captured_at)
    await settle(t)
    await t.album.step(captured_at + round_trip_s)

    assert tracked(t).started_at == captured_at - 30.0


async def test_the_seed_lands_where_the_match_ended_not_where_the_clip_did() -> None:
    captured_at, unmatched_s = 40.0, 2.5
    clip_s = Config().audio.clip_s
    t = await unseeded_album(
        replace(
            IDENT,
            play_offset_ms=30_000,
            sample_end_ms=int((clip_s - unmatched_s) * 1000),
        )
    )

    t.identify.schedule(captured_at, "test", delay=0.0)
    await t.album.step(captured_at)
    await settle(t)
    await t.album.step(captured_at + 1.0)

    assert tracked(t).started_at == captured_at - unmatched_s - 30.0


async def test_contextless_gap_dropped_when_identified_track_predates_it() -> None:
    t = await unseeded_album(replace(IDENT, play_offset_ms=27_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # starts the track at 50 - 27 = 23, before the gap

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_identified"]
    assert now_playing_of(t.sink, 0).track.title == "One"


async def test_contextless_gap_emitted_when_identified_track_starts_after_it() -> None:
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # starts the track at 50 - 12 = 38, after the gap

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(t.sink, 2).track.title == "One"


async def test_contextless_gap_flushed_when_arbitration_runs_out_of_patience() -> None:
    t = await unseeded_album(None)

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 49.0)
    await poll_identify(t, 67.0)
    await poll_identify(t, 91.0)  # the third attempt ends the withholding

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started"]
    assert t.identify.pending is not None


_UNTIMED = replace(
    RELEASE, tracks=tuple(replace(track, duration_ms=None) for track in RELEASE.tracks)
)


def _seeded_from_the_fingerprint(playhead: Playhead, index: int = 1) -> None:
    track = _UNTIMED.tracks[index - 1]
    playhead.seed(
        Readings(Reading(release=_UNTIMED, track=track, similarity=0.9)),
        replace(IDENT, duration_ms=200_000),
        now=0.0,
    )


async def test_seeded_boundary_gap_dropped_when_the_same_track_is_confirmed() -> None:
    t = await unseeded_album(IDENT)
    _seeded_from_the_fingerprint(t.playhead)
    t.playhead.mark_verified(t.playhead.context())

    await gap_at(t, now=201.0)
    await resume_at(t, now=205.0)
    await poll_identify(t, 217.0)

    assert t.sink.sent == []
    assert tracked(t).track.index == 1


async def test_seeded_boundary_gap_emitted_when_the_next_track_is_found() -> None:
    t = await unseeded_album(IDENT, match_track=RELEASE.tracks[1])
    _seeded_from_the_fingerprint(t.playhead)

    await gap_at(t, now=201.0)
    await resume_at(t, now=205.0)
    await poll_identify(t, 217.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(t.sink, 2).track.title == "Two"


async def test_spurious_gap_resumes_the_paused_identify_with_remaining_attempts() -> (
    None
):
    t = await seeded_album()
    t.identify.schedule(0.0, "needle_down")
    t.identify.rejected(0.0)

    await gap_at(t, now=10.0)
    await resume_at(t, now=15.0)

    assert pending(t).due == 15.0 + 12.0
    assert pending(t).attempts == 1


async def test_boundary_identification_records_observed_duration(
    tmp_path: Path,
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)

    t.identifier.ident = replace(IDENT, title="Two", play_offset_ms=0)
    t.collection.answer = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], similarity=0.9),
    )
    t.identify.schedule(205.0, "overrun", delay=0.0)
    await poll_identify(t, 205.0)

    assert cache.observed_ms(1, "A1") == 205_000


async def test_a_local_advance_measures_the_track_without_the_gap_after_it(
    tmp_path: Path,
) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)

    await gap_at(t, now=199.0)
    await resume_at(t, now=204.0)

    assert cache.observed_ms(1, "A1") == 199_000


async def test_run_out_blip_reverting_to_playing_emits_nothing() -> None:
    t = await seeded_album()

    await transition_at(
        t, TurntableState.PLAYING, TurntableState.RUN_OUT_GROOVE, now=100.0
    )
    await transition_at(
        t, TurntableState.RUN_OUT_GROOVE, TurntableState.PLAYING, now=105.0
    )

    assert t.sink.sent == []


async def test_run_out_surviving_its_window_is_announced() -> None:
    t = await seeded_album()

    await transition_at(
        t, TurntableState.PLAYING, TurntableState.RUN_OUT_GROOVE, now=100.0
    )
    await t.album.step(111.0)  # 11 s in, under RUN_OUT_CONFIRM_S (12)
    await t.album.step(112.5)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended"]


async def test_second_gap_while_holding_drops_the_resume_and_keeps_the_gap() -> None:
    t = await unseeded_album(None)

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await gap_at(t, now=40.0)
    await transition_at(t, TurntableState.SILENCE, TurntableState.STOPPED, now=50.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "playback_ended"]


class _GrowingCollection(FakeCollection):
    def __init__(self, *, accepts_requests: bool = True):
        super().__init__(None, accepts_requests=accepts_requests)

    def add(self, match: Reading) -> None:
        self.answer = (match,)

    def finds_the_record(self, match: Reading) -> None:
        self.add(match)
        self._generation += 1


class _CountingIdentifier(FakeIdentifier):
    def __init__(self, ident: Identification | None):
        super().__init__(ident)
        self.calls = 0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        return await super().identify(wav)


BOUGHT_TODAY = Reading(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)


def album_over(
    collection: FakeCollection, identifier: FakeIdentifier
) -> AlbumSessionUnderTest:
    t = fakes.album(collection=collection, identifier=identifier)
    t.machine.state = TurntableState.PLAYING
    return t


async def test_unrecognized_record_asks_for_the_collections_new_additions() -> None:
    collection = _GrowingCollection()
    t = album_over(collection, _CountingIdentifier(IDENT))

    identified = await identify_once(t, 0.0)

    assert not identified
    assert collection.requests == 1


async def test_a_record_the_fetch_turns_up_is_matched_without_identifying_again() -> (
    None
):
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENT)
    t = album_over(collection, identifier)
    await identify_once(t, 0.0)

    collection.finds_the_record(BOUGHT_TODAY)
    await rematch_at(t, now=5.0)

    assert tracked(t).track.title == "One"
    assert [kind for kind, _ in t.sink.sent] == ["track_identified"]
    assert identifier.calls == 1


async def test_a_record_the_fetch_turns_up_starts_where_the_clip_was_taken() -> None:
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENT)
    t = album_over(collection, identifier)
    await identify_once(t, 0.0)
    first_time = album_over(FakeCollection(BOUGHT_TODAY), _CountingIdentifier(IDENT))
    await identify_once(first_time, 0.0)

    collection.finds_the_record(BOUGHT_TODAY)
    await rematch_at(t, now=5.0)

    assert identifier.calls == 1
    assert tracked(t).started_at == tracked(first_time).started_at


async def test_nothing_is_rematched_while_the_collection_is_unchanged() -> None:
    collection = _GrowingCollection()
    t = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(t, 0.0)

    collection.add(BOUGHT_TODAY)
    await rematch_at(t, now=5.0)

    assert t.playhead.now_playing is None
    assert t.sink.sent == []


async def test_a_held_identification_is_dropped_once_playback_ends() -> None:
    collection = _GrowingCollection()
    t = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(t, 0.0)

    await transition_at(t, TurntableState.PLAYING, TurntableState.IDLE, now=3.0)
    collection.finds_the_record(BOUGHT_TODAY)
    await rematch_at(t, now=5.0)

    assert t.playhead.now_playing is None
    assert t.sink.sent == []


async def test_a_refused_request_holds_no_identification_to_rematch() -> None:
    collection = _GrowingCollection(accepts_requests=False)
    t = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(t, 0.0)

    collection.finds_the_record(BOUGHT_TODAY)
    await rematch_at(t, now=5.0)

    assert t.playhead.now_playing is None
    assert t.sink.sent == []


class _RefusingIdentifier(FakeIdentifier):
    def __init__(self, retry_after_s: float):
        super().__init__(None)
        self.retry_after_s = retry_after_s
        self.calls = 0

    def answers_again(self) -> None:
        self.retry_after_s = 0.0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        if self.retry_after_s:
            return Refused(
                code=3003, detail="limit exceeded", retry_after_s=self.retry_after_s
            )
        return await super().identify(wav)


def refused_album(
    retry_after_s: float,
) -> tuple[AlbumSessionUnderTest, _RefusingIdentifier]:
    identifier = _RefusingIdentifier(retry_after_s)
    t = fakes.album(identifier=identifier)
    t.machine.state = TurntableState.PLAYING
    return t, identifier


async def test_a_refusal_spends_no_identify_attempts() -> None:
    t, _ = refused_album(600.0)
    t.identify.schedule(0.0, "needle_down")

    for now in (12.0, 700.0, 1400.0):
        await poll_identify(t, now)

    assert pending(t).attempts == 0


async def test_a_refusal_waits_out_what_the_service_asked_for() -> None:
    t, _ = refused_album(60.0)
    t.identify.schedule(0.0, "needle_down")

    await poll_identify(t, 12.0)

    assert pending(t).due == 72.0


async def test_identification_resumes_once_the_service_answers_again() -> None:
    t, identifier = refused_album(60.0)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)

    identifier.answers_again()
    await poll_identify(t, 72.0)

    assert identifier.calls == 2
    assert pending(t).attempts == 1


_UNTIMED_LAST = Release(
    discogs_id=2,
    title="EP",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=None),
    ),
)


async def test_advancing_onto_the_last_track_does_not_end_the_side() -> None:
    t = await seeded_album(release=_UNTIMED_LAST, match=first_track_of(_UNTIMED_LAST))

    await gap_at(t, now=199.0)
    await resume_at(t, now=203.0)

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    assert endings
    assert [e.side_ended for e in endings] == [False]


async def test_a_held_gap_is_reported_as_of_when_the_track_ended() -> None:
    ended_at = datetime(2026, 8, 8, 1, 0, 0, tzinfo=UTC)
    settled_at = datetime(2026, 8, 8, 1, 0, 24, tzinfo=UTC)
    clock = SimpleNamespace(now=ended_at)
    t = await seeded_album(match=first_track_of(RELEASE), wall_clock=lambda: clock.now)

    await gap_at(t, now=199.0)
    clock.now = settled_at
    await resume_at(t, now=203.0)

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    assert endings
    assert endings[0].occurred_at == ended_at


async def test_a_held_resume_starts_the_track_when_the_music_came_back() -> None:
    quiet_at = datetime(2026, 9, 11, 17, 21, 5, tzinfo=UTC)
    music_at = datetime(2026, 9, 11, 17, 21, 9, tzinfo=UTC)
    settled_at = datetime(2026, 9, 11, 17, 22, 12, tzinfo=UTC)
    clock = SimpleNamespace(now=quiet_at)
    t = fakes.album(
        match=Reading(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),
        ident=replace(IDENT, play_offset_ms=12_000),
        wall_clock=lambda: clock.now,
    )
    await _already_playing(t)

    await gap_at(t, now=27.0)
    clock.now = music_at
    await resume_at(t, now=37.0)
    clock.now = settled_at
    await poll_identify(t, 50.0)

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    starts = [e for e in t.sink.received if isinstance(e, TrackStarted)]
    assert [e.occurred_at for e in endings] == [quiet_at]
    assert [e.occurred_at for e in starts] == [music_at]


async def test_a_seed_landing_in_the_quiet_keeps_its_anchor_and_is_measured(
    journal_file: Path,
) -> None:
    t = await unseeded_album(replace(IDENT, play_offset_ms=20_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0, music_since=33.5)
    await poll_identify(t, 50.0)  # start at 30, 3.5 s before the attack

    assert tracked(t).started_at == 30.0
    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [3500]


async def test_a_quiet_stretch_is_measured_only_against_its_own_playback(
    journal_file: Path,
) -> None:
    t = await unseeded_album(replace(IDENT, play_offset_ms=20_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)

    t.identifier.ident = replace(IDENT, play_offset_ms=65_000)
    await transition_at(t, TurntableState.PLAYING, TurntableState.STOPPED, now=60.0)
    await transition_at(t, TurntableState.STOPPED, TurntableState.IDLE, now=70.0)
    await transition_at(t, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=80.0)
    await transition_at(t, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=81.0)
    t.identify.schedule(81.0, "test", delay=0.0)
    await poll_identify(t, 95.0)

    # A side ending rotates the journal, so the seeds are across its files.
    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [7000, None]


async def test_a_gap_settling_into_the_run_out_ends_the_side() -> None:
    t = await seeded_album()
    t.sink.received.clear()

    await gap_at(t, now=199.0)
    await transition_at(
        t, TurntableState.SILENCE, TurntableState.RUN_OUT_GROOVE, now=216.0
    )
    await t.album.step(229.0)  # past RUN_OUT_CONFIRM_S (12) after 216

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    assert [e.side_ended for e in endings] == [True]
