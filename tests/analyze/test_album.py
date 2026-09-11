"""Gap webhook suppression: spurious gaps are silent, real gaps are emitted."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from now_spinning import journal
from now_spinning.analyze.album import collection_resolver
from now_spinning.analyze.playhead import NowPlaying, Playhead
from now_spinning.analyze.turntable import TurntableState
from now_spinning.collection.collection import InMemoryCollection, Match
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
from now_spinning.identify.identification import (
    Identification,
    IdentifyOutcome,
    Refused,
)
from now_spinning.identify.scheduler import PendingIdentify
from now_spinning.journal.reader import of_kind
from now_spinning.playback import TrackEnded, TrackIdentified, TrackStarted
from tests import fakes
from tests.fakes import (
    AlbumUnderTest,
    FakeCollection,
    FakeIdentifier,
    now_playing_of,
)

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", index=1, title="One", duration_ms=200_000),
        Track(position="A2", index=2, title="Two", duration_ms=200_000),
    ),
)
IDENT = Identification(
    title="One",
    artist="Artist",
    album="Album",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)


def tracked(t: AlbumUnderTest) -> NowPlaying:
    """Where the album's playhead is."""
    now_playing = t.playhead.now_playing
    assert now_playing is not None
    return now_playing


def pending(t: AlbumUnderTest) -> PendingIdentify:
    """The identification the album has scheduled."""
    assert t.identify.pending is not None
    return t.identify.pending


async def seeded_album() -> AlbumUnderTest:
    t = fakes.album()
    t.playhead.seed(
        (Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),),
        IDENT,
        now=0.0,
    )
    await _already_playing(t)
    return t


async def _already_playing(t: AlbumUnderTest) -> None:
    """Put the album where a seeded playhead implies it is: mid-track.

    A live session reaches here through the transitions that open a side and
    a track, which is what tells an ending it has something to end. So these
    tests go through them too, then forget what the setup produced: the side
    opening is not what any of them is about.
    """
    await transition_at(t, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0)
    await transition_at(t, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0)
    t.sink.sent.clear()
    t.sink.received.clear()
    t.identify.abandon("test setup")


async def transition_at(
    t: AlbumUnderTest,
    before: TurntableState,
    after: TurntableState,
    *,
    now: float,
    music_since: float | None = None,
) -> None:
    """Step the album on the transition the turntable would have reported."""
    t.machine.emit(before, after, music_since=music_since)
    await t.album.step(now)


async def gap_at(t: AlbumUnderTest, now: float) -> None:
    await transition_at(t, TurntableState.PLAYING, TurntableState.SILENCE, now=now)


async def resume_at(
    t: AlbumUnderTest, now: float, *, music_since: float | None = None
) -> None:
    await transition_at(
        t,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
        now=now,
        music_since=music_since,
    )


async def rematch_at(t: AlbumUnderTest, now: float) -> None:
    """Offer a held identification to the collection, and take the answer.

    The second look runs off the loop like the first, so a test driving the
    album step by step has to let it land before asking what came of it."""
    await t.album.step(now)
    await t.held.wait_for_answer()
    await t.album.step(now)


async def test_spurious_gap_within_track_emits_nothing() -> None:
    t = await seeded_album()

    # Quiet passage early in the track: gap + resume well before 50% played.
    await gap_at(t, now=10.0)
    await resume_at(t, now=15.0)

    assert t.sink.sent == []
    assert tracked(t).track.index == 1


async def test_ambiguous_resume_is_suppressed_and_verified_by_identifying() -> None:
    t = await seeded_album()

    # Resume in the ambiguous band (50-95% of expected duration): could be a
    # quiet tail or the next track. Nothing is emitted; an identification arbitrates.
    await gap_at(t, now=145.0)
    await resume_at(t, now=150.0)

    assert t.sink.sent == []
    assert tracked(t).track.index == 1  # not advanced
    assert t.identify.pending is not None  # verification scheduled


async def test_real_gap_advancing_track_emits_gap_then_playing() -> None:
    t = await seeded_album()

    # Resume past the track's expected end: a genuine track boundary.
    await gap_at(t, now=201.0)
    await resume_at(t, now=205.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(t.sink, 2).track_title == "Two"


async def test_overrun_with_no_gap_triggers_one_reidentify() -> None:
    t = await seeded_album()

    # Track 1 is 200s; playhead far past it with no gap seen.
    await t.album.step(215.0)

    assert pending(t).due == 215.0

    # A long outro must not retrigger for the same track.
    t.identify.stop_asking()  # as if the attempt gave up
    await t.album.step(230.0)

    assert t.identify.pending is None


async def test_no_overrun_before_expected_end_plus_grace() -> None:
    t = await seeded_album()

    await t.album.step(205.0)  # within the 10s grace

    assert t.identify.pending is None


async def test_gap_escalating_to_stopped_emits_gap_first() -> None:
    t = await seeded_album()

    await gap_at(t, now=10.0)
    await transition_at(t, TurntableState.SILENCE, TurntableState.STOPPED, now=18.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "playback_ended"]


async def identify_once(t: AlbumUnderTest, now: float = 0.0) -> bool:
    """Run one identification end to end; returns whether it was accepted.

    Production splits this across two steps, the clip going out in one and the
    answer landing in a later one, so a test that wants a whole identification
    has to drive both.
    """
    generation = t.generation.value
    t.identify.schedule(now, "test", delay=0.0)
    await poll_identify(t, now)
    return t.generation.value != generation


async def settle(t: AlbumUnderTest) -> None:
    """Wait for an identification already on its way, if there is one."""
    await t.identify.wait_for_answer()


async def poll_identify(t: AlbumUnderTest, now: float) -> None:
    """Send a due identification and let its answer land: two steps, as a
    live session takes them."""
    await t.album.step(now)
    await settle(t)
    await t.album.step(now)


# The confidence bars and the playhead-reachability rule are weighed in
# events/acceptance.py and tested there. What is here is the one thing that
# needs a whole album: that a rejection leaves the session's playhead alone.

# Four tracks, so a match can miss the playhead in either direction.
_SUITE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=tuple(
        Track(position=f"A{i}", index=i, title=f"T{i}", duration_ms=200_000)
        for i in range(1, 5)
    ),
)
# Below min_confidence (50) but above min_confidence_in_collection (25): the band
# where owning the record is what carries the match.
_WEAK = 31


async def test_rejected_weak_match_leaves_the_playhead_alone() -> None:
    def _match(i: int) -> Match:
        return Match(release=_SUITE, track=_SUITE.tracks[i - 1], similarity=0.9)

    t = fakes.album(match=_match(2), ident=replace(IDENT, confidence=_WEAK))
    t.playhead.seed((_match(4),), IDENT, now=0.0)

    assert not await identify_once(t, 0.0)
    assert tracked(t).track.position == "A4"


def _strip_durations(t: AlbumUnderTest) -> None:
    release = replace(
        RELEASE, tracks=tuple(replace(x, duration_ms=None) for x in RELEASE.tracks)
    )
    t.playhead.seed(
        (Match(release=release, track=release.tracks[0], similarity=0.9),),
        replace(IDENT, duration_ms=None),
        now=0.0,
    )


async def test_verified_same_guard_skipped_without_a_timing_model() -> None:
    # With no durations every resume is VERIFY; a stale verified-same must
    # not suppress identification forever (it swallowed half a side on Marbled).
    t = await seeded_album()
    _strip_durations(t)
    t.playhead.mark_verified(t.playhead.context())

    await gap_at(t, now=100.0)
    await resume_at(t, now=104.0)

    assert t.identify.pending is not None


async def test_advance_into_durationless_track_spends_its_identify() -> None:
    # Track One has a duration (so the resume advances confidently) but
    # track Two has none: the advance must schedule the one identify that
    # seeds the identified duration.
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    t = await seeded_album()
    t.playhead.seed(
        (Match(release=release, track=release.tracks[0], similarity=0.9),),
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
    # The advance into track Two reported a track the sinks cannot time, and
    # the identify it spends supplies the duration. That has to go out even
    # though the track is the one they were already told about: a display's
    # progress bar has nothing to advance until it does.
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    t = fakes.album(
        match=Match(release=release, track=release.tracks[1], similarity=0.9),
        ident=replace(IDENT, title="Two", duration_ms=180_000, play_offset_ms=12_000),
    )
    t.playhead.seed(
        (Match(release=release, track=release.tracks[0], similarity=0.9),),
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
    assert now_playing_of(t.sink, 0).duration_ms == 180_000
    event = t.sink.received[0]
    assert isinstance(event, TrackIdentified)
    # The track is the one the advance already reported, so this fulfils it.
    assert not event.corrects


async def test_identification_confirming_a_timed_track_tells_the_sinks_nothing() -> (
    None
):
    match = Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)
    t = fakes.album(match=match, ident=IDENT)
    t.playhead.seed((match,), IDENT, now=0.0)
    await _already_playing(t)

    assert await identify_once(t, now=100.0)

    assert t.sink.sent == []


def failing_album(**kwargs: object) -> AlbumUnderTest:
    """An album whose every identify attempt fails."""
    return fakes.album(ident=None, **kwargs)  # pyright: ignore[reportArgumentType]


async def test_identify_retries_back_off_and_send_longer_samples() -> None:
    source = fakes.ClipLoggingSource()
    t = failing_album(source=source)
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")  # due at clip_s = 12

    attempted: list[float] = []
    while (scheduled := t.identify.pending) is not None:
        attempted.append(scheduled.due)
        await poll_identify(t, attempted[-1])

    # Spacing grows off clip_s, capped, spanning a whole track rather than
    # only its first minute.
    assert attempted == [12.0, 30.0, 54.0, 84.0, 120.0, 162.0]
    # First attempt samples clip_s; retries send the whole ring.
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

    assert max(gaps) == 45.0  # _IDENTIFY_RETRY_MAX_S
    assert gaps[-1] == 45.0


async def test_resume_defers_an_identification_that_came_due_during_the_gap() -> None:
    t = failing_album()
    t.playhead.seed(
        (Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),),
        IDENT,
        now=0.0,
    )
    t.identify.schedule(0.0, "needle_down")  # due at 12

    await gap_at(t, now=5.0)
    await resume_at(t, now=40.0)

    # Firing at the resume would clip the 35 s of silence the ring now holds.
    assert pending(t).due == 40.0 + 12.0


async def test_flapping_quiet_cannot_keep_re_spending_identify_attempts() -> None:
    t = failing_album()
    t.playhead.seed(
        (Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),),
        IDENT,
        now=0.0,
    )
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    # Each flap drops a clip already on the network and re-schedules against
    # post-gap audio. The call was still made, so it costs an attempt.
    calls = 0
    while t.identify.pending is not None and calls < 20:
        now = pending(t).due
        await t.album.step(now)
        calls += 1
        await gap_at(t, now=now + 1.0)
        await resume_at(t, now=now + 2.0)

    assert calls == t.config.identify.max_attempts


class _BrokenIdentifier(FakeIdentifier):
    """A client that raises rather than answering."""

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
    # Cancelling a task that already returned never reads its exception, so
    # without this the only trace is asyncio's own warning at collection.
    assert [f["work"] for f in failures] == ["identify"]


async def test_repeated_flapping_stops_deferring_the_identification() -> None:
    t = failing_album()
    t.machine.state = TurntableState.PLAYING
    t.identify.schedule(0.0, "needle_down")

    for start in (5.0, 25.0, 45.0, 65.0, 85.0):
        await gap_at(t, now=start)
        await resume_at(t, now=start + 10.0)

    # Deferred three times, then left alone: a quiet track must not postpone
    # its identification for the whole side.
    assert pending(t).deferrals == 3
    assert pending(t).due == 75.0 + 12.0  # the third resume


# -- gaps held before any identification ---------------------------------------


async def unseeded_album(
    ident: Identification | None,
    match_track: Track = RELEASE.tracks[0],
    durations: DurationCache | None = None,
) -> AlbumUnderTest:
    t = fakes.album(
        match=Match(release=RELEASE, track=match_track, similarity=0.9),
        ident=ident,
        durations=durations,
    )
    await _already_playing(t)
    return t


async def test_a_slow_answer_anchors_the_track_where_the_clip_was_taken() -> None:
    """The round trip must not push the track's start later by its own length.

    The play offset is measured against the clip that was sent, so the only
    moment it can be subtracted from is the moment that clip was captured.
    Subtracting it from the moment the answer arrived instead would slide
    every start later by the whole round trip — and with it the playhead,
    the end-of-side signal, the overrun check, and every observed duration.
    """
    captured_at, round_trip_s = 40.0, 9.0
    t = await unseeded_album(replace(IDENT, play_offset_ms=30_000))

    t.identify.schedule(captured_at, "test", delay=0.0)
    await t.album.step(captured_at)
    await settle(t)
    # The answer lands nine seconds of loop later, as a real one would.
    await t.album.step(captured_at + round_trip_s)

    assert tracked(t).started_at == captured_at - 30.0


async def test_the_seed_lands_where_the_match_ended_not_where_the_clip_did() -> None:
    """The identifier matches a region of the clip, and stops short of its end.

    The offset it reports is measured against the end of that region, so
    subtracting it from the clip's end instead starts the track late by
    whatever went unmatched — a second or more, varying per call, under
    everything the playhead times.
    """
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
    # The play offset puts the track's start before the gap began: the gap
    # was a quiet passage, so only the context update goes out.
    t = await unseeded_album(replace(IDENT, play_offset_ms=27_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # seeds started_at = 50 - 27 = 23

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_identified"]
    assert now_playing_of(t.sink, 0).track_title == "One"


async def test_contextless_gap_emitted_when_identified_track_starts_after_it() -> None:
    # The identified track started around the resume: the gap was real.
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # seeds started_at = 50 - 12 = 38

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(t.sink, 2).track_title == "One"


async def test_contextless_gap_flushed_when_arbitration_runs_out_of_patience() -> None:
    t = await unseeded_album(None)  # every attempt fails

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)  # identify due at 49
    await poll_identify(t, 49.0)
    await poll_identify(t, 67.0)
    await poll_identify(t, 91.0)  # third attempt: stop withholding

    states = [kind for kind, _ in t.sink.sent]
    # Nothing ever named the track, so the start goes out unaccompanied;
    # the panel waits out its grace and says so.
    assert states == ["track_ended", "track_started"]
    # Identification carries on with whatever attempts remain.
    assert t.identify.pending is not None


# A tracklist Discogs left blank, so a seed adopts the identification's own
# duration: the band where the timing model is armed but must not advance the
# playhead locally, because the identification may have matched another edit.
_UNTIMED = replace(
    RELEASE, tracks=tuple(replace(track, duration_ms=None) for track in RELEASE.tracks)
)


def _seeded_from_the_fingerprint(playhead: Playhead, index: int = 1) -> None:
    """Seed a track whose only duration came from the identification."""
    track = _UNTIMED.tracks[index - 1]
    playhead.seed(
        (Match(release=_UNTIMED, track=track, similarity=0.9),),
        replace(IDENT, duration_ms=200_000),
        now=0.0,
    )


async def test_seeded_boundary_gap_dropped_when_the_same_track_is_confirmed() -> None:
    # The identification seeded the duration, so a resume past its expected end can't be
    # trusted to advance locally, even after a prior same-track verify.
    # The fingerprint confirms the same track: a wrong-edit duration, not
    # a boundary, so nothing goes out.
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
    assert now_playing_of(t.sink, 2).track_title == "Two"


async def test_spurious_gap_resumes_the_paused_identify_with_remaining_attempts() -> (
    None
):
    t = await seeded_album()
    t.identify.schedule(0.0, "needle_down")
    t.identify.rejected(0.0)  # one attempt spent

    # A quiet passage misread as a gap pauses the identification; the
    # same-track resume restarts it against post-gap audio.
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
    await poll_identify(t, 12.0)  # seeds track One, started at 0

    # The next identification lands on track Two: One's span closes at the
    # boundary the identification anchors for Two.
    t.identifier.ident = replace(IDENT, title="Two", play_offset_ms=0)
    t.collection.answer = (
        Match(release=RELEASE, track=RELEASE.tracks[1], similarity=0.9),
    )
    t.identify.schedule(205.0, "overrun", delay=0.0)
    await poll_identify(t, 205.0)

    assert cache.observed_ms(1, "A1") == 205_000


async def test_a_local_advance_measures_the_track_without_the_gap_after_it(
    tmp_path: Path,
) -> None:
    """Closing the span at the resume put the whole inter-track silence
    inside the track, and a published duration counts it on neither."""
    cache = DurationCache(tmp_path / "durations.json")
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)  # seeds track One, started at 0

    await gap_at(t, now=199.0)
    await resume_at(t, now=204.0)

    assert cache.observed_ms(1, "A1") == 199_000


async def test_drifted_reseed_disqualifies_the_observation(tmp_path: Path) -> None:
    cache = DurationCache(tmp_path / "durations.json")
    t = await unseeded_album(replace(IDENT, play_offset_ms=12_000), durations=cache)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)  # seeds track One, started at 0

    # A same-track re-seed whose offset moves the start anchor far (a capped
    # or wrong-edit offset): nothing this span measures can be believed.
    t.identifier.ident = replace(IDENT, play_offset_ms=10_000)
    t.identify.schedule(100.0, "overrun", delay=0.0)
    await poll_identify(t, 100.0)  # anchor would move to 90

    t.identifier.ident = replace(IDENT, title="Two", play_offset_ms=0)
    t.collection.answer = (
        Match(release=RELEASE, track=RELEASE.tracks[1], similarity=0.9),
    )
    t.identify.schedule(205.0, "overrun", delay=0.0)
    await poll_identify(t, 205.0)

    assert cache.observed_ms(1, "A1") is None


async def test_run_out_blip_reverting_to_playing_emits_nothing() -> None:
    t = await seeded_album()

    # A quiet fade can blip into run-out and right back: suppress both.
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
    await t.album.step(111.0)  # within the window: still held
    await t.album.step(112.5)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended"]


async def test_second_gap_while_holding_drops_the_resume_and_keeps_the_gap() -> None:
    t = await unseeded_album(None)

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await gap_at(t, now=40.0)  # quiet again: one continuous gap
    await transition_at(t, TurntableState.SILENCE, TurntableState.STOPPED, now=50.0)

    states = [kind for kind, _ in t.sink.sent]
    assert states == ["track_ended", "playback_ended"]


# -- a record bought since startup ---------------------------------------------


class _GrowingCollection(FakeCollection):
    """A collection with nothing in it until a fetch turns the record up."""

    def __init__(self, *, accepts_requests: bool = True):
        super().__init__(None)
        self._accepts_requests = accepts_requests

    def add(self, match: Match) -> None:
        """The record arrives, with nothing announcing it."""
        self.answer = (match,)

    def finds_the_record(self, match: Match) -> None:
        """A fetch pass turns the record up and says so."""
        self.add(match)
        self._generation += 1


class _CountingIdentifier(FakeIdentifier):
    def __init__(self, ident: Identification | None):
        super().__init__(ident)
        self.calls = 0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        return await super().identify(wav)


BOUGHT_TODAY = Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9)


def album_over(
    collection: FakeCollection, identifier: FakeIdentifier
) -> AlbumUnderTest:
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


async def test_nothing_is_rematched_while_the_collection_is_unchanged() -> None:
    collection = _GrowingCollection()
    t = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(t, 0.0)

    collection.add(BOUGHT_TODAY)  # arrived, but no fetch announced it
    await rematch_at(t, now=5.0)

    assert t.playhead.now_playing is None
    assert t.sink.sent == []


async def test_a_held_identification_is_dropped_once_playback_ends() -> None:
    collection = _GrowingCollection()
    t = album_over(collection, _CountingIdentifier(IDENT))
    await identify_once(t, 0.0)

    t.machine.state = TurntableState.IDLE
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


# -- a service that turns the request away ----------------------------------------


class _RefusingIdentifier(FakeIdentifier):
    """A service refusing to serve us, for as long as it says."""

    def __init__(self, retry_after_s: float):
        super().__init__(None)
        self.retry_after_s = retry_after_s
        self.calls = 0

    def answers_again(self) -> None:
        """The quota resets, the key is fixed: back to ordinary answers."""
        self.retry_after_s = 0.0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        if self.retry_after_s:
            return Refused(
                code=3003, detail="limit exceeded", retry_after_s=self.retry_after_s
            )
        return await super().identify(wav)


def refused_album(retry_after_s: float) -> tuple[AlbumUnderTest, _RefusingIdentifier]:
    identifier = _RefusingIdentifier(retry_after_s)
    t = fakes.album(identifier=identifier)
    t.machine.state = TurntableState.PLAYING
    return t, identifier


async def test_a_refusal_spends_no_identify_attempts() -> None:
    t, _ = refused_album(600.0)
    t.identify.schedule(0.0, "needle_down")

    for now in (12.0, 700.0, 1400.0):
        await poll_identify(t, now)

    # The request reached no fingerprint, so an attempt spent on it would
    # leave the track unidentified once the refusal lifts.
    assert pending(t).attempts == 0


async def test_a_refusal_waits_out_what_the_service_asked_for() -> None:
    t, _ = refused_album(60.0)
    t.identify.schedule(0.0, "needle_down")

    await poll_identify(t, 12.0)

    assert pending(t).due == 72.0  # the far side of it


async def test_identification_resumes_once_the_service_answers_again() -> None:
    t, identifier = refused_album(60.0)
    t.identify.schedule(0.0, "needle_down")
    await poll_identify(t, 12.0)

    identifier.answers_again()
    await poll_identify(t, 72.0)

    # Two calls made, but only the one that reached a fingerprint is charged.
    assert identifier.calls == 2
    assert pending(t).attempts == 1


# -- which of the identifier's candidates the shelf takes ---------------------


def _candidate(title: str, artist: str, confidence: float) -> Identification:
    return Identification(
        title=title,
        artist=artist,
        album=None,
        fingerprint_id="x",
        duration_ms=None,
        play_offset_ms=0,
        confidence=confidence,
    )


_LA_LA_LAND = Release(
    discogs_id=9713132,
    title="La La Land (Original Motion Picture Soundtrack)",
    artist="Justin Hurwitz",
    tracks=(
        Track("A1", 1, "Another Day Of Sun", None),
        Track("A6", 6, "City Of Stars", None),
    ),
)


async def test_a_lower_ranked_candidate_wins_when_it_is_the_record_owned() -> None:
    # A real response: a cue from a deluxe edition of the same score outranked
    # the pressing on the shelf by three points.
    resolve = collection_resolver(InMemoryCollection([_LA_LA_LAND]), Config())

    resolution = await resolve(
        (
            _candidate("Credits", "Justin Hurwitz", 52),
            _candidate("Another Day Of Sun", "La La Land Cast", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.resolved[0].track.position == "A1"
    # The taken candidate's own timing, not the one ranked above it.
    assert resolution.identification.confidence == 49


async def test_candidates_matching_alike_are_separated_by_confidence() -> None:
    # Two pressings of one track: the identifier's score is what says which
    # edit is playing, and so where in the track the needle is.
    resolve = collection_resolver(InMemoryCollection([_LA_LA_LAND]), Config())

    resolution = await resolve(
        (
            _candidate("Another Day Of Sun", "La La Land Cast", 46),
            _candidate("Another Day Of Sun", "La La Land Cast", 49),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.identification.confidence == 49


async def test_candidates_matching_different_records_are_separated_by_credit() -> None:
    # A real session: the identifier's first candidate named a title exactly
    # as one record on the shelf lists it and its second as another does, at
    # equal confidence. Each matches its record perfectly, so the title says
    # nothing about which is on the platter, and the identifier's order
    # between them is not evidence either. The credit is.
    night_train = Release(
        discogs_id=5179490,
        title="Night Train",
        artist="The Oscar Peterson Trio",
        tracks=(Track("B4", 10, "Band Call", None),),
    )
    ellington = Release(
        discogs_id=2226368,
        title="This Is Duke Ellington",
        artist="Duke Ellington",
        tracks=(Track("D2", 17, "Caravan", None),),
    )
    resolve = collection_resolver(
        InMemoryCollection([ellington, night_train]), Config()
    )

    resolution = await resolve(
        (
            _candidate("Caravan", "The Oscar Peterson Trio", 100),
            _candidate("Band Call", "The Oscar Peterson Trio", 100),
        ),
        None,
    )

    assert resolution is not None
    assert resolution.resolved[0].release.discogs_id == 5179490
    assert resolution.identification.title == "Band Call"


# A side whose last track carries no duration, which is the record the
# playhead cannot time: it counts as end of side from its first second, so
# that a run-out is detectable at all.
_UNTIMED_LAST = Release(
    discogs_id=2,
    title="EP",
    artist="Artist",
    tracks=(
        Track(position="A1", index=1, title="One", duration_ms=200_000),
        Track(position="A2", index=2, title="Two", duration_ms=None),
    ),
)


async def test_advancing_onto_the_last_track_does_not_end_the_side() -> None:
    # A real session: the gap between A6 and A7 was held, the resume advanced
    # the playhead onto A7 — the side's last track, and duration-less — and
    # the held gap was then reported against a playhead that had already
    # moved. The panel showed "end of side" until the next track drew over it.
    t = fakes.album(
        match=Match(
            release=_UNTIMED_LAST, track=_UNTIMED_LAST.tracks[0], similarity=0.9
        )
    )
    async with t.album:
        await transition_at(t, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0)
        await transition_at(
            t, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0
        )
        t.playhead.seed(
            (
                Match(
                    release=_UNTIMED_LAST, track=_UNTIMED_LAST.tracks[0], similarity=0.9
                ),
            ),
            IDENT,
            now=0.0,
        )
        t.sink.sent.clear()
        t.sink.received.clear()

        # The first track plays out, and the resume steps onto the last one.
        await gap_at(t, now=199.0)
        await resume_at(t, now=203.0)

        endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
        assert endings
        assert [e.side_ended for e in endings] == [False]


async def test_a_held_gap_is_reported_as_of_when_the_track_ended() -> None:
    # A gap is held until a resume proves it real, which took up to 24 s in a
    # real session. A sink builds its timeline from occurred_at, so the track
    # has to end when the quiet began rather than when the hold settled.
    ended_at = datetime(2026, 8, 8, 1, 0, 0, tzinfo=UTC)
    settled_at = datetime(2026, 8, 8, 1, 0, 24, tzinfo=UTC)
    clock = SimpleNamespace(now=ended_at)
    t = fakes.album(
        match=Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),
        wall_clock=lambda: clock.now,
    )
    async with t.album:
        await transition_at(t, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0)
        await transition_at(
            t, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0
        )
        t.playhead.seed(
            (Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),),
            IDENT,
            now=0.0,
        )
        t.sink.received.clear()

        await gap_at(t, now=199.0)  # the track ends here
        clock.now = settled_at
        await resume_at(t, now=203.0)  # and only here is the gap proven real

        endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
        assert endings
        assert endings[0].occurred_at == ended_at


async def test_a_held_resume_starts_the_track_when_the_music_came_back() -> None:
    # With no context, both the gap and the resume are held while an
    # identification arbitrates, which took 63 s in a real session. The gap
    # already carried the moment the quiet began; the resume was stamped at
    # the flush, so a sink was told the next track began a minute after its
    # music did.
    quiet_at = datetime(2026, 9, 11, 17, 21, 5, tzinfo=UTC)
    music_at = datetime(2026, 9, 11, 17, 21, 9, tzinfo=UTC)
    settled_at = datetime(2026, 9, 11, 17, 22, 12, tzinfo=UTC)
    clock = SimpleNamespace(now=quiet_at)
    t = fakes.album(
        match=Match(release=RELEASE, track=RELEASE.tracks[0], similarity=0.9),
        ident=replace(IDENT, play_offset_ms=12_000),
        wall_clock=lambda: clock.now,
    )
    await _already_playing(t)

    await gap_at(t, now=27.0)
    clock.now = music_at
    await resume_at(t, now=37.0)  # held: nothing is tracked to judge it
    clock.now = settled_at
    await poll_identify(t, 50.0)  # and only here does the answer arbitrate

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    starts = [e for e in t.sink.received if isinstance(e, TrackStarted)]
    assert [e.occurred_at for e in endings] == [quiet_at]
    assert [e.occurred_at for e in starts] == [music_at]


async def test_a_seed_is_measured_to_the_attack_not_to_the_transition(
    journal_file: Path,
) -> None:
    # The machine reports a resume a debounce after the music starts, so
    # measuring to the transition would overstate every distance by it.
    t = await unseeded_album(replace(IDENT, play_offset_ms=20_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0, music_since=33.5)
    await poll_identify(t, 50.0)  # the offset puts the start at 30

    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [3500]


async def test_a_seed_landing_in_the_quiet_keeps_its_anchor_and_is_measured() -> None:
    # A real session: the play offset put A2's start 2.6 s into the silence
    # the music resumed from. The anchor stands, because every moment the
    # signal offers to correct it to is a threshold crossing that a soft
    # attack reaches later than it begins. What the journal gains is the
    # distance, so a record matching another edit can be seen.
    t = await unseeded_album(replace(IDENT, play_offset_ms=20_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # the offset puts the start at 30

    assert tracked(t).started_at == 30.0


async def test_a_quiet_stretch_is_measured_only_against_its_own_playback(
    journal_file: Path,
) -> None:
    # The distance from a seed's anchor to the music is journaled, and the
    # quiet it is measured against belongs to the playback that ended. Kept
    # past that, it would be measured against the next side's first anchor,
    # minutes of idle away.
    t = await unseeded_album(replace(IDENT, play_offset_ms=20_000))

    await gap_at(t, now=27.0)
    await resume_at(t, now=37.0)
    await poll_identify(t, 50.0)  # the offset puts the start at 30, in the quiet

    # The side ends, and another goes on, whose own answer is anchored at 30
    # too. The ended side's quiet says nothing about this one.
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
    # A last track whose duration runs long leaves the playhead short of the
    # end when the quiet begins, so the hold records that no side ended. The
    # run-out that follows proves otherwise, and its own ending is dropped
    # behind the gap's, which closed the track.
    t = await seeded_album()
    t.sink.received.clear()

    await gap_at(t, now=199.0)
    await transition_at(
        t, TurntableState.SILENCE, TurntableState.RUN_OUT_GROOVE, now=216.0
    )
    await t.album.step(229.0)  # past the confirmation window

    endings = [e for e in t.sink.received if isinstance(e, TrackEnded)]
    assert [e.side_ended for e in endings] == [True]
