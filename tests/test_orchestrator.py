"""Gap webhook suppression: spurious gaps are silent, real gaps are emitted."""

import json

import numpy as np
import pytest

from record_keeper import journal
from record_keeper.audio.capture import AudioStalled
from record_keeper.catalog.discogs import Match
from record_keeper.config import Config
from record_keeper.models import Identification, Release, State, Track, Transition
from record_keeper.notify.events import EventDispatcher
from record_keeper.orchestrator import Orchestrator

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
    acrid="x",
    duration_ms=200_000,
    play_offset_ms=0,
    score=90,
)


class FakeSink:
    """Captures dispatched events as (state, now_playing) pairs."""

    def __init__(self):
        self.sent = []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def handle(self, event, previous):
        self.sent.append((event.state, event.now_playing))


def dispatcher_with_sink():
    sink = FakeSink()
    return EventDispatcher([sink]), sink


def seeded_orchestrator():
    events, notifier = dispatcher_with_sink()
    orchestrator = Orchestrator(
        Config(), source=None, collection=None, acr=None, events=events
    )
    orchestrator._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    return orchestrator, notifier


async def gap_at(orchestrator, now):
    await orchestrator._handle(Transition.now(State.PLAYING, State.SILENCE), now)


async def resume_at(orchestrator, now):
    await orchestrator._handle(Transition.now(State.SILENCE, State.PLAYING), now)


async def test_spurious_gap_within_track_emits_nothing():
    orchestrator, notifier = seeded_orchestrator()

    # Quiet passage early in the track: gap + resume well before 50% played.
    await gap_at(orchestrator, now=10.0)
    await resume_at(orchestrator, now=15.0)

    assert notifier.sent == []
    assert orchestrator._tracker.now_playing.track.index == 1


async def test_ambiguous_resume_is_suppressed_and_verified_via_acr():
    orchestrator, notifier = seeded_orchestrator()

    # Resume in the ambiguous band (50-95% of expected duration): could be a
    # quiet tail or the next track. Nothing is emitted; ACR arbitrates.
    await gap_at(orchestrator, now=145.0)
    await resume_at(orchestrator, now=150.0)

    assert notifier.sent == []
    assert orchestrator._tracker.now_playing.track.index == 1  # not advanced
    assert orchestrator._pending_identify is not None  # verification scheduled


async def test_real_gap_advancing_track_emits_gap_then_playing():
    orchestrator, notifier = seeded_orchestrator()

    # Resume past the track's expected end: a genuine track boundary.
    await gap_at(orchestrator, now=201.0)
    await resume_at(orchestrator, now=205.0)

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.PLAYING]
    playing_data = notifier.sent[1][1]
    assert playing_data["track_title"] == "Two"


def test_overrun_with_no_gap_triggers_one_reidentify():
    orchestrator, _ = seeded_orchestrator()
    orchestrator._machine.state = State.PLAYING

    # Track 1 is 200s; playhead far past it with no gap seen.
    orchestrator._check_overrun(now=215.0)

    assert orchestrator._pending_identify.due == 215.0

    # A long outro must not retrigger for the same track.
    orchestrator._pending_identify = None  # as if the attempt gave up
    orchestrator._check_overrun(now=230.0)

    assert orchestrator._pending_identify is None


def test_no_overrun_before_expected_end_plus_grace():
    orchestrator, _ = seeded_orchestrator()
    orchestrator._machine.state = State.PLAYING

    orchestrator._check_overrun(now=205.0)  # within the 10s grace

    assert orchestrator._pending_identify is None


async def test_gap_escalating_to_stopped_emits_gap_first():
    orchestrator, notifier = seeded_orchestrator()

    await gap_at(orchestrator, now=10.0)
    await orchestrator._handle(Transition.now(State.SILENCE, State.STOPPED), 18.0)

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.STOPPED]


# -- score gating with the collection as a prior -------------------------------


class _FakeSource:
    sample_rate = 8_000
    overruns = 0

    def read_seconds(self, seconds):
        import numpy as np

        return np.zeros((int(self.sample_rate * seconds), 1), dtype=np.int16)


class _FakeAcr:
    cool_off_remaining_s = 0

    def __init__(self, ident):
        self._ident = ident

    async def identify(self, wav):
        return self._ident


async def identify_once(orchestrator, now=0.0, *, attempt=0):
    """Run one identification end to end; returns whether it was accepted.

    Production splits this across two steps — the clip goes out in one and
    the answer lands in a later one — so a test that wants a whole
    identification has to drive both halves.
    """
    epoch = orchestrator._epoch
    await orchestrator._submit_identify(now, attempt=attempt)
    await settle(orchestrator)
    await orchestrator._apply_identify(now)
    await flush_durations(orchestrator)
    return orchestrator._epoch != epoch


async def settle(orchestrator):
    """Wait for an identification already on its way, if there is one."""
    import asyncio

    flight = orchestrator._in_flight
    if flight is not None:
        await asyncio.gather(flight.task, return_exceptions=True)


async def flush_durations(orchestrator):
    """Wait for an observed duration still being written out.

    The write is fire-and-forget in production — a track boundary does not
    stop for an fsync — so a test reading the cache back has to wait for it.
    """
    import asyncio

    if orchestrator._duration_write is not None:
        await asyncio.gather(orchestrator._duration_write, return_exceptions=True)


async def poll_identify(orchestrator, now):
    """Poll for a due identification and let its answer land."""
    await orchestrator._apply_identify(now)
    await orchestrator._poll_identify(now)
    await settle(orchestrator)
    await orchestrator._apply_identify(now)
    await flush_durations(orchestrator)


class _FakeCollection:
    def __init__(self, match):
        self._match = match

    def match(self, ident, threshold, *, prefer=None):
        return self._match


async def _identify_with(score, in_collection):
    from dataclasses import replace

    match = (
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9)
        if in_collection
        else None
    )
    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(match),
        acr=_FakeAcr(replace(IDENT, score=score)),
        events=EventDispatcher([FakeSink()]),
    )
    return await identify_once(orchestrator, 0.0)


async def test_low_score_accepted_when_release_is_in_the_collection():
    # Real sessions: correct collection-confirmed guesses at 31 and 40.
    assert await _identify_with(score=31, in_collection=True)


async def test_low_score_rejected_without_a_collection_match():
    assert not await _identify_with(score=42, in_collection=False)


async def test_score_below_collection_bar_rejected_even_with_a_match():
    assert not await _identify_with(score=20, in_collection=True)


async def test_confident_score_still_accepted():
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
# Below acr.min_score (50) but above min_score_in_collection (25): the band
# where owning the record is what carries the match.
_WEAK = 31


async def _identify_landing_on(index, *, score, playhead=None):
    """Identify onto track ``index`` with the playhead sitting on ``playhead``."""
    from dataclasses import replace

    def _match(i):
        return Match(release=_SUITE, track=_SUITE.tracks[i - 1], score=0.9)

    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(_match(index)),
        acr=_FakeAcr(replace(IDENT, score=score)),
        events=EventDispatcher([FakeSink()]),
    )
    if playhead is not None:
        orchestrator._tracker.seed(_match(playhead), IDENT, now=0.0)
    return await identify_once(orchestrator, 0.0)


async def test_weak_match_on_the_tracked_track_is_accepted():
    assert await _identify_landing_on(2, score=_WEAK, playhead=2)


async def test_weak_match_on_the_next_track_is_accepted():
    assert await _identify_landing_on(3, score=_WEAK, playhead=2)


async def test_weak_match_jumping_backwards_loses_to_the_playhead():
    # The needle cannot have gone from track 4 back to track 2 unaided; on a
    # record of variations a weak fingerprint matches the wrong track easily.
    assert not await _identify_landing_on(2, score=_WEAK, playhead=4)


async def test_weak_match_skipping_a_track_loses_to_the_playhead():
    assert not await _identify_landing_on(4, score=_WEAK, playhead=2)


async def test_confident_match_may_land_anywhere():
    # A lift and re-drop mid-side; only weak matches defer to the playhead.
    assert await _identify_landing_on(2, score=90, playhead=4)


async def test_weak_match_is_unconstrained_before_anything_is_tracked():
    assert await _identify_landing_on(4, score=_WEAK, playhead=None)


async def test_rejected_weak_match_leaves_the_playhead_alone():
    from dataclasses import replace

    def _match(i):
        return Match(release=_SUITE, track=_SUITE.tracks[i - 1], score=0.9)

    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(_match(2)),
        acr=_FakeAcr(replace(IDENT, score=_WEAK)),
        events=EventDispatcher([FakeSink()]),
    )
    orchestrator._tracker.seed(_match(4), IDENT, now=0.0)

    assert not await identify_once(orchestrator, 0.0)
    assert orchestrator._tracker.now_playing.track.position == "A4"


def _strip_durations(orchestrator):
    from dataclasses import replace as dc_replace

    release = dc_replace(
        RELEASE, tracks=tuple(dc_replace(t, duration_ms=None) for t in RELEASE.tracks)
    )
    ident = replace_ident_duration_none()
    orchestrator._tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), ident, now=0.0
    )


def replace_ident_duration_none():
    from dataclasses import replace as dc_replace

    return dc_replace(IDENT, duration_ms=None)


async def test_verified_same_guard_skipped_without_a_timing_model():
    # With no durations every resume is VERIFY; a stale verified-same must
    # not suppress ACR forever (it swallowed half a side on Marbled).
    orchestrator, _ = seeded_orchestrator()
    _strip_durations(orchestrator)
    orchestrator._verified_same = orchestrator._context_key()

    await gap_at(orchestrator, now=100.0)
    await resume_at(orchestrator, now=104.0)

    assert orchestrator._pending_identify is not None


async def test_advance_into_durationless_track_spends_its_identify():
    from dataclasses import replace as dc_replace

    # Track One has a duration (so the resume advances confidently) but
    # track Two has none: the advance must schedule the one identify that
    # seeds ACR's duration.
    release = dc_replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], dc_replace(RELEASE.tracks[1], duration_ms=None)),
    )
    orchestrator, notifier = seeded_orchestrator()
    orchestrator._tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), IDENT, now=0.0
    )

    await gap_at(orchestrator, now=199.0)
    await resume_at(orchestrator, now=203.0)

    assert orchestrator._tracker.now_playing.track.position == "A2"
    assert orchestrator._pending_identify is not None
    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.PLAYING]


class _RecordingSource(_FakeSource):
    def __init__(self):
        self.requested = []

    def read_seconds(self, seconds):
        self.requested.append(seconds)
        return super().read_seconds(seconds)


def failing_orchestrator(source=None):
    return Orchestrator(
        Config(),
        source=source or _RecordingSource(),
        collection=_FakeCollection(None),
        acr=_FakeAcr(None),  # every attempt fails
        events=EventDispatcher([FakeSink()]),
    )


async def test_identify_retries_back_off_and_send_longer_samples():
    source = _RecordingSource()
    orchestrator = failing_orchestrator(source)
    orchestrator._machine.state = State.PLAYING
    orchestrator._schedule_identify(0.0, "needle_down")  # due at sample_s = 12

    attempted = []
    while orchestrator._pending_identify is not None:
        attempted.append(orchestrator._pending_identify.due)
        await poll_identify(orchestrator, attempted[-1])

    # Spacing grows off sample_s, capped, spanning a whole track rather than
    # only its first minute.
    assert attempted == [12.0, 30.0, 54.0, 84.0, 120.0, 162.0]
    # First attempt samples sample_s; retries send the whole ring.
    assert source.requested == [12.0] + [20.0] * 5


async def test_retry_spacing_stops_growing_at_the_cap():
    orchestrator = failing_orchestrator()
    orchestrator._config.acr.identify_max_attempts = 12
    orchestrator._machine.state = State.PLAYING
    orchestrator._schedule_identify(0.0, "needle_down")

    gaps = []
    while orchestrator._pending_identify is not None:
        due = orchestrator._pending_identify.due
        await poll_identify(orchestrator, due)
        if orchestrator._pending_identify is not None:
            gaps.append(orchestrator._pending_identify.due - due)

    assert max(gaps) == 45.0  # _IDENTIFY_RETRY_MAX_S
    assert gaps[-1] == 45.0


async def test_resume_defers_an_identification_that_came_due_during_the_gap():
    orchestrator = failing_orchestrator()
    orchestrator._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    orchestrator._schedule_identify(0.0, "needle_down")  # due at 12

    await gap_at(orchestrator, now=5.0)
    await resume_at(orchestrator, now=40.0)

    # Firing at the resume would clip the 35 s of silence the ring now holds.
    assert orchestrator._pending_identify.due == 40.0 + 12.0


async def test_flapping_quiet_cannot_keep_re_spending_the_identify_budget():
    orchestrator = failing_orchestrator()
    orchestrator._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    orchestrator._machine.state = State.PLAYING
    orchestrator._schedule_identify(0.0, "needle_down")

    # Each flap drops a clip already on the network and re-schedules against
    # post-gap audio. The call was still made, so the budget has to shrink.
    calls = 0
    while orchestrator._pending_identify is not None and calls < 20:
        now = orchestrator._pending_identify.due
        await orchestrator._poll_identify(now)
        calls += 1
        await gap_at(orchestrator, now=now + 1.0)
        await resume_at(orchestrator, now=now + 2.0)

    assert calls == orchestrator._config.acr.identify_max_attempts


async def test_an_identification_that_errored_before_being_dropped_is_journaled(
    tmp_path,
):
    class _BrokenAcr:
        cool_off_remaining_s = 0

        async def identify(self, wav):
            raise RuntimeError("boom")

    journal.configure(tmp_path / "session.jsonl")
    orchestrator = failing_orchestrator()
    orchestrator._acr = _BrokenAcr()
    await orchestrator._submit_identify(0.0)
    await settle(orchestrator)

    orchestrator._cancel_identify("gap")

    journal.close()
    failures = [
        json.loads(line)
        for line in (tmp_path / "session.jsonl").read_text().splitlines()
        if json.loads(line)["kind"] == "work.failed"
    ]
    # Cancelling a task that already returned never reads its exception, so
    # without this the only trace is asyncio's own warning at collection.
    assert [f["work"] for f in failures] == ["identify"]


async def test_repeated_flapping_stops_deferring_the_identification():
    orchestrator = failing_orchestrator()
    orchestrator._machine.state = State.PLAYING
    orchestrator._schedule_identify(0.0, "needle_down")

    for start in (5.0, 25.0, 45.0, 65.0, 85.0):
        await gap_at(orchestrator, now=start)
        await resume_at(orchestrator, now=start + 10.0)

    # Deferred three times, then left alone: a quiet track must not postpone
    # its identification for the whole side.
    assert orchestrator._pending_identify.deferrals == 3
    assert orchestrator._pending_identify.due == 75.0 + 12.0  # the third resume


# -- gaps held before any identification ---------------------------------------


def unseeded_orchestrator(ident, match_track=RELEASE.tracks[0], durations=None):
    events, notifier = dispatcher_with_sink()
    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(
            Match(release=RELEASE, track=match_track, score=0.9)
        ),
        acr=_FakeAcr(ident),
        events=events,
        durations=durations,
    )
    orchestrator._machine.state = State.PLAYING
    return orchestrator, notifier


async def test_a_slow_answer_anchors_the_track_where_the_clip_was_taken():
    """The round trip must not push the track's start later by its own length.

    ACR measures its play offset against the clip it was sent, so the only
    moment it can be subtracted from is the moment that clip was captured.
    Subtracting it from the moment the answer arrived instead would slide
    every start later by the whole round trip — and with it the playhead,
    the end-of-side signal, the overrun check, and every observed duration.
    """
    from dataclasses import replace

    captured_at, round_trip_s = 40.0, 9.0
    orchestrator, _ = unseeded_orchestrator(replace(IDENT, play_offset_ms=30_000))

    await orchestrator._submit_identify(captured_at)
    await settle(orchestrator)
    # The answer lands nine seconds of loop later, as a real one would.
    await orchestrator._apply_identify(captured_at + round_trip_s)

    assert orchestrator._tracker.now_playing.started_at == captured_at - 30.0


async def test_contextless_gap_dropped_when_identified_track_predates_it():
    from dataclasses import replace

    # ACR's play offset puts the track's start before the gap began: the gap
    # was a quiet passage, so only the context update goes out.
    ident = replace(IDENT, play_offset_ms=27_000)
    orchestrator, notifier = unseeded_orchestrator(ident)

    await gap_at(orchestrator, now=27.0)
    await resume_at(orchestrator, now=37.0)
    await poll_identify(orchestrator, 50.0)  # seeds started_at = 50 - 27 = 23

    states = [state for state, _ in notifier.sent]
    assert states == [State.PLAYING]
    assert notifier.sent[0][1]["track_title"] == "One"


async def test_contextless_gap_emitted_when_identified_track_starts_after_it():
    from dataclasses import replace

    # The identified track started around the resume: the gap was real.
    ident = replace(IDENT, play_offset_ms=12_000)
    orchestrator, notifier = unseeded_orchestrator(ident)

    await gap_at(orchestrator, now=27.0)
    await resume_at(orchestrator, now=37.0)
    await poll_identify(orchestrator, 50.0)  # seeds started_at = 50 - 12 = 38

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.PLAYING]
    assert notifier.sent[1][1]["track_title"] == "One"


async def test_contextless_gap_flushed_when_arbitration_runs_out_of_patience():
    orchestrator, notifier = unseeded_orchestrator(None)  # every attempt fails

    await gap_at(orchestrator, now=27.0)
    await resume_at(orchestrator, now=37.0)  # identify due at 49
    await poll_identify(orchestrator, 49.0)
    await poll_identify(orchestrator, 67.0)
    await poll_identify(orchestrator, 91.0)  # third attempt: stop withholding

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.PLAYING]
    # Identification carries on with the rest of its budget.
    assert orchestrator._pending_identify is not None


async def test_seeded_boundary_gap_dropped_when_acr_confirms_the_same_track():
    # ACR seeded the duration, so a resume past its expected end can't be
    # trusted to advance locally, even after a prior same-track verify.
    # The fingerprint confirms the same track: a wrong-edit duration, not
    # a boundary, so nothing goes out.
    orchestrator, notifier = unseeded_orchestrator(IDENT)
    orchestrator._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    orchestrator._tracker.now_playing.duration_seeded = True
    orchestrator._verified_same = orchestrator._context_key()

    await gap_at(orchestrator, now=201.0)
    await resume_at(orchestrator, now=205.0)
    await poll_identify(orchestrator, 217.0)

    assert notifier.sent == []
    assert orchestrator._tracker.now_playing.track.index == 1


async def test_seeded_boundary_gap_emitted_when_acr_finds_the_next_track():
    orchestrator, notifier = unseeded_orchestrator(IDENT, match_track=RELEASE.tracks[1])
    orchestrator._tracker.seed(
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9), IDENT, now=0.0
    )
    orchestrator._tracker.now_playing.duration_seeded = True

    await gap_at(orchestrator, now=201.0)
    await resume_at(orchestrator, now=205.0)
    await poll_identify(orchestrator, 217.0)

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.PLAYING]
    assert notifier.sent[1][1]["track_title"] == "Two"


async def test_spurious_gap_resumes_the_paused_identify_with_its_budget():
    orchestrator, _ = seeded_orchestrator()
    orchestrator._schedule_identify(0.0, "needle_down")
    orchestrator._pending_identify.attempts = 1

    # A quiet passage misread as a gap pauses the identification; the
    # same-track resume restarts it against post-gap audio.
    await gap_at(orchestrator, now=10.0)
    await resume_at(orchestrator, now=15.0)

    assert orchestrator._pending_identify.due == 15.0 + 12.0
    assert orchestrator._pending_identify.attempts == 1


async def test_boundary_identification_records_observed_duration(tmp_path):
    from dataclasses import replace

    from record_keeper.catalog.durations import DurationCache

    cache = DurationCache(tmp_path / "durations.json")
    orchestrator, _ = unseeded_orchestrator(
        replace(IDENT, play_offset_ms=12_000), durations=cache
    )
    orchestrator._schedule_identify(0.0, "needle_down")
    await poll_identify(orchestrator, 12.0)  # seeds track One, started at 0

    # The next identification lands on track Two: One's span closes at the
    # boundary ACR anchors for Two.
    orchestrator._acr._ident = replace(IDENT, title="Two", play_offset_ms=0)
    orchestrator._collection._match = Match(
        release=RELEASE, track=RELEASE.tracks[1], score=0.9
    )
    orchestrator._schedule_identify(205.0, "overrun", delay=0.0)
    await poll_identify(orchestrator, 205.0)

    assert cache.observed_ms(1, "A1") == 205_000


async def test_drifted_reseed_disqualifies_the_observation(tmp_path):
    from dataclasses import replace

    from record_keeper.catalog.durations import DurationCache

    cache = DurationCache(tmp_path / "durations.json")
    orchestrator, _ = unseeded_orchestrator(
        replace(IDENT, play_offset_ms=12_000), durations=cache
    )
    orchestrator._schedule_identify(0.0, "needle_down")
    await poll_identify(orchestrator, 12.0)  # seeds track One, started at 0

    # A same-track re-seed whose offset moves the start anchor far (a capped
    # or wrong-edit offset): nothing this span measures can be believed.
    orchestrator._acr._ident = replace(IDENT, play_offset_ms=10_000)
    orchestrator._schedule_identify(100.0, "overrun", delay=0.0)
    await poll_identify(orchestrator, 100.0)  # anchor would move to 90

    orchestrator._acr._ident = replace(IDENT, title="Two", play_offset_ms=0)
    orchestrator._collection._match = Match(
        release=RELEASE, track=RELEASE.tracks[1], score=0.9
    )
    orchestrator._schedule_identify(205.0, "overrun", delay=0.0)
    await poll_identify(orchestrator, 205.0)

    assert cache.observed_ms(1, "A1") is None


async def test_run_out_blip_reverting_to_playing_emits_nothing():
    orchestrator, notifier = seeded_orchestrator()

    # A quiet fade can blip into run-out and right back: suppress both.
    await orchestrator._handle(
        Transition.now(State.PLAYING, State.RUN_OUT_GROOVE), 100.0
    )
    await orchestrator._handle(
        Transition.now(State.RUN_OUT_GROOVE, State.PLAYING), 105.0
    )

    assert notifier.sent == []


async def test_run_out_surviving_its_window_is_announced():
    orchestrator, notifier = seeded_orchestrator()

    await orchestrator._handle(
        Transition.now(State.PLAYING, State.RUN_OUT_GROOVE), 100.0
    )
    await orchestrator._poll_run_out(111.0)  # within the window: still held
    await orchestrator._poll_run_out(112.5)

    states = [state for state, _ in notifier.sent]
    assert states == [State.RUN_OUT_GROOVE]


async def test_second_gap_while_holding_drops_the_resume_and_keeps_the_gap():
    orchestrator, notifier = unseeded_orchestrator(None)

    await gap_at(orchestrator, now=27.0)
    await resume_at(orchestrator, now=37.0)
    await gap_at(orchestrator, now=40.0)  # quiet again: one continuous gap
    await orchestrator._handle(Transition.now(State.SILENCE, State.STOPPED), 50.0)

    states = [state for state, _ in notifier.sent]
    assert states == [State.SILENCE, State.STOPPED]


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

    def read_latest(self, frames):
        return np.zeros((frames, self.channels), dtype=np.int16)

    def read_seconds(self, seconds):
        return np.zeros((10, self.channels), dtype=np.int16)


async def test_stalled_source_aborts_the_run_loop_instead_of_reading_stale_audio():
    events, _ = dispatcher_with_sink()
    source = SilentSource(stalled=True)
    orchestrator = Orchestrator(
        Config(), source, collection=None, acr=None, events=events
    )

    with pytest.raises(AudioStalled):
        await orchestrator.run()

    assert source.stopped


# -- a record bought since startup ---------------------------------------------


class _GrowingCollection:
    """A collection with nothing in it until the record is added."""

    def __init__(self):
        self._match = None

    def add(self, match):
        self._match = match

    def match(self, ident, threshold, *, prefer=None):
        return self._match


class _FakeRefresher:
    def __init__(self, *, accepts_requests=True):
        self.generation = 0
        self.requests = 0
        self._accepts_requests = accepts_requests

    def request_additions(self):
        self.requests += 1
        return self._accepts_requests

    def finds_the_record(self, collection, match):
        collection.add(match)
        self.generation += 1


class _CountingAcr(_FakeAcr):
    def __init__(self, ident):
        super().__init__(ident)
        self.calls = 0

    async def identify(self, wav):
        self.calls += 1
        return await super().identify(wav)


BOUGHT_TODAY = Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9)


def orchestrator_over(collection, refresher, acr):
    events, notifier = dispatcher_with_sink()
    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=collection,
        acr=acr,
        events=events,
        refresher=refresher,
    )
    orchestrator._machine.state = State.PLAYING
    return orchestrator, notifier


async def test_unrecognized_record_asks_for_the_collections_new_additions():
    refresher = _FakeRefresher()
    orchestrator, _ = orchestrator_over(
        _GrowingCollection(), refresher, _CountingAcr(IDENT)
    )

    identified = await identify_once(orchestrator, 0.0)

    assert not identified
    assert refresher.requests == 1


async def test_a_record_the_refresh_turns_up_is_matched_without_asking_acr_again():
    collection, refresher, acr = (
        _GrowingCollection(),
        _FakeRefresher(),
        _CountingAcr(IDENT),
    )
    orchestrator, notifier = orchestrator_over(collection, refresher, acr)
    await identify_once(orchestrator, 0.0)

    refresher.finds_the_record(collection, BOUGHT_TODAY)
    await orchestrator._poll_new_releases(now=5.0)

    assert orchestrator._tracker.now_playing.track.title == "One"
    assert [state for state, _ in notifier.sent] == [State.PLAYING]
    assert acr.calls == 1


async def test_nothing_is_rematched_while_the_collection_is_unchanged():
    collection, refresher = _GrowingCollection(), _FakeRefresher()
    orchestrator, notifier = orchestrator_over(
        collection, refresher, _CountingAcr(IDENT)
    )
    await identify_once(orchestrator, 0.0)

    collection.add(BOUGHT_TODAY)  # arrived, but no refresh announced it
    await orchestrator._poll_new_releases(now=5.0)

    assert orchestrator._tracker.now_playing is None
    assert notifier.sent == []


async def test_a_held_identification_is_dropped_once_playback_ends():
    collection, refresher = _GrowingCollection(), _FakeRefresher()
    orchestrator, notifier = orchestrator_over(
        collection, refresher, _CountingAcr(IDENT)
    )
    await identify_once(orchestrator, 0.0)

    orchestrator._machine.state = State.IDLE
    refresher.finds_the_record(collection, BOUGHT_TODAY)
    await orchestrator._poll_new_releases(now=5.0)

    assert orchestrator._tracker.now_playing is None
    assert notifier.sent == []


async def test_a_refused_request_holds_no_identification_to_rematch():
    collection = _GrowingCollection()
    refresher = _FakeRefresher(accepts_requests=False)
    orchestrator, notifier = orchestrator_over(
        collection, refresher, _CountingAcr(IDENT)
    )
    await identify_once(orchestrator, 0.0)

    refresher.finds_the_record(collection, BOUGHT_TODAY)
    await orchestrator._poll_new_releases(now=5.0)

    assert orchestrator._tracker.now_playing is None
    assert notifier.sent == []


# -- an ACRCloud cool-off -------------------------------------------------------


class _CoolingOffAcr(_FakeAcr):
    """A client sitting out a refusal: it makes no call and returns nothing."""

    def __init__(self, remaining_s):
        super().__init__(None)
        self.cool_off_remaining_s = remaining_s
        self.calls = 0

    async def identify(self, wav):
        self.calls += 1
        return None


def cooling_off_orchestrator(remaining_s):
    acr = _CoolingOffAcr(remaining_s)
    orchestrator = Orchestrator(
        Config(),
        source=_FakeSource(),
        collection=_FakeCollection(None),
        acr=acr,
        events=EventDispatcher([FakeSink()]),
    )
    orchestrator._machine.state = State.PLAYING
    return orchestrator, acr


async def test_a_cool_off_spends_no_identify_attempts():
    orchestrator, acr = cooling_off_orchestrator(600.0)
    orchestrator._schedule_identify(0.0, "needle_down")

    for now in (12.0, 100.0, 400.0):
        await poll_identify(orchestrator, now)

    # The call was never made, so an attempt spent here would reach nothing
    # and leave the track unidentified once the cool-off lifts.
    assert acr.calls == 0
    assert orchestrator._pending_identify.attempts == 0


async def test_identification_resumes_when_the_cool_off_runs_out():
    orchestrator, acr = cooling_off_orchestrator(60.0)
    orchestrator._schedule_identify(0.0, "needle_down")

    await poll_identify(orchestrator, 12.0)
    assert orchestrator._pending_identify.due == 72.0  # the far side of it

    acr.cool_off_remaining_s = 0
    await poll_identify(orchestrator, 72.0)

    assert acr.calls == 1
    assert orchestrator._pending_identify.attempts == 1


# -- a capture interface dropping blocks ----------------------------------------


class _DroppingSource(SilentSource):
    def __init__(self):
        super().__init__(stalled=False)
        self.overruns = 0


def journaled_overruns(tmp_path) -> list[dict]:
    journal.close()
    return [
        json.loads(line)
        for line in (tmp_path / "session.jsonl").read_text().splitlines()
        if json.loads(line)["kind"] == "audio.overruns"
    ]


def overrun_orchestrator(tmp_path, source):
    journal.configure(tmp_path / "session.jsonl")
    return Orchestrator(
        Config(), source, collection=None, acr=None, events=EventDispatcher([])
    )


def test_dropped_blocks_are_journaled_as_the_count_grows(tmp_path):
    source = _DroppingSource()
    orchestrator = overrun_orchestrator(tmp_path, source)

    source.overruns = 3
    orchestrator._report_overruns(now=100.0)
    source.overruns = 5
    orchestrator._report_overruns(now=120.0)  # inside the reporting interval
    orchestrator._report_overruns(now=200.0)

    reported = journaled_overruns(tmp_path)
    assert [(r["total"], r["since_last"]) for r in reported] == [(3, 3), (5, 2)]


def test_a_healthy_interface_journals_nothing(tmp_path):
    orchestrator = overrun_orchestrator(tmp_path, _DroppingSource())

    orchestrator._report_overruns(now=100.0)
    orchestrator._report_overruns(now=500.0)

    assert journaled_overruns(tmp_path) == []


# -- the level trace ------------------------------------------------------------


def journaled_levels(tmp_path) -> list[dict]:
    journal.close()
    return [
        json.loads(line)
        for line in (tmp_path / "session.jsonl").read_text().splitlines()
        if json.loads(line)["kind"] == "levels"
    ]


def level_orchestrator(tmp_path, state):
    journal.configure(tmp_path / "session.jsonl")
    orchestrator = Orchestrator(
        Config(), source=None, collection=None, acr=None, events=EventDispatcher([])
    )
    orchestrator._machine.state = state
    return orchestrator


def test_playing_is_traced_a_block_at_a_time(tmp_path):
    orchestrator = level_orchestrator(tmp_path, State.PLAYING)
    for level in range(-60, -50):  # one second of 100 ms blocks
        orchestrator._record_level(float(level), floor=-83.0)

    (record,) = journaled_levels(tmp_path)
    assert record["block_ms"] == 100
    assert record["dbfs"] == [float(level) for level in range(-60, -50)]


def test_idle_is_traced_a_second_at_a_time(tmp_path):
    """The state a turntable spends its months in costs a tenth as much."""
    orchestrator = level_orchestrator(tmp_path, State.IDLE)
    for _ in range(60):
        for level in range(-90, -80):  # ten blocks make one journaled level
            orchestrator._record_level(float(level), floor=-83.0)

    (record,) = journaled_levels(tmp_path)
    assert record["block_ms"] == 1000
    # The loudest block of each second: an average would bury a needle drop.
    assert record["dbfs"] == [-81.0] * 60


def test_leaving_idle_closes_the_coarse_batch_off(tmp_path):
    """A record's block_ms has to fit every level in it."""
    orchestrator = level_orchestrator(tmp_path, State.IDLE)
    for _ in range(20):
        orchestrator._record_level(-90.0, floor=-83.0)
    orchestrator._machine.state = State.PLAYING
    for _ in range(10):
        orchestrator._record_level(-50.0, floor=-83.0)

    coarse, fine = journaled_levels(tmp_path)
    assert (coarse["block_ms"], coarse["dbfs"]) == (1000, [-90.0, -90.0])
    assert (fine["block_ms"], fine["dbfs"]) == (100, [-50.0] * 10)
