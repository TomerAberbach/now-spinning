from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from now_spinning import journal
from now_spinning.analyze.identify_scheduler import PendingIdentify, ScheduleReason
from now_spinning.analyze.playhead import NowPlaying, Playhead, PlayheadAsk
from now_spinning.analyze.turntable import (
    IntoPlaying,
    TrackEndDensity,
    TurntableState,
    TurntableTransition,
)
from now_spinning.audio.source import AudioSource
from now_spinning.collection.collection import Query, Reading, Readings
from now_spinning.collection.durations import DurationCache
from now_spinning.collection.release import Release, Track, TrackRef
from now_spinning.config import Config
from now_spinning.identify.identification import (
    Identification,
    IdentifyOutcome,
    Refused,
)
from now_spinning.journal.reader import of_kind
from now_spinning.playback import (
    IdentifiedAs,
    PlaybackEnded,
    RecordEnded,
    TrackEnded,
    TrackIdentified,
    TrackStarted,
)
from tests import fakes
from tests.fakes import (
    AlbumSessionUnderTest,
    FakeCollection,
    FakeIdentifier,
    now_playing_of,
)


async def test_spurious_gap_within_track_emits_nothing() -> None:
    under_test = await seeded_album_session()

    await gap_at(under_test, now=10.0)
    await resume_at(under_test, now=15.0)

    assert under_test.sink.sent == []
    assert tracked(under_test).track.index == 1


async def test_ambiguous_resume_is_held_and_verified_by_identifying() -> None:
    under_test = await seeded_album_session()

    await gap_at(under_test, now=145.0)
    await resume_at(under_test, now=150.0)  # 75% in: inside the 0.5 to 0.95 band

    assert under_test.sink.sent == []
    assert tracked(under_test).track.index == 1
    assert under_test.identify_scheduler.pending_identify is not None


async def test_a_resume_after_the_needle_was_lifted_mid_track_is_verified() -> None:
    under_test = await seeded_album_session()
    await gap_at(under_test, now=40.0)

    under_test.turntable.emit(
        IntoPlaying(TurntableState.SILENCE, music_since=45.0, at_the_floor=True)
    )
    await under_test.album_session.step(45.0)

    assert under_test.identify_scheduler.pending_identify is not None


async def test_real_gap_advancing_track_emits_gap_then_playing() -> None:
    under_test = await seeded_album_session()

    await gap_at(under_test, now=201.0)
    await resume_at(under_test, now=205.0)

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(under_test.sink, 2).track.title == "Two"


async def test_overrun_with_no_gap_triggers_one_reidentify() -> None:
    under_test = await seeded_album_session()

    await under_test.album_session.step(215.0)

    assert pending_identify(under_test).due == 215.0

    # A retrigger at 230 would then show as pending.
    under_test.identify_scheduler.stop_asking()
    await under_test.album_session.step(230.0)

    assert under_test.identify_scheduler.pending_identify is None


async def test_an_overrun_is_journaled_with_how_close_it_came_to_a_gap(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    under_test.turntable.measure_track_end(TrackEndDensity(music=0.15, audible=0.31))

    await under_test.album_session.step(215.0)

    journal.close()
    (overrun,) = of_kind(journal_file, "playhead.overrun")
    assert (overrun["music_fraction"], overrun["audible_fraction"]) == (0.15, 0.31)


async def test_an_overrun_clip_begins_where_the_track_should_have_ended(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    await under_test.album_session.step(215.0)

    await under_test.album_session.step(216.0)
    await under_test.identify_scheduler.wait_for_answer()

    journal.close()
    (request,) = of_kind(journal_file, "identify.request")
    assert request["seconds"] == 16.0  # from 200 s, A1's published end


async def test_no_overrun_before_expected_end_plus_grace() -> None:
    under_test = await seeded_album_session()

    await under_test.album_session.step(205.0)  # 5 s over, under max_overrun_s (10)

    assert under_test.identify_scheduler.pending_identify is None


async def test_gap_escalating_to_stopped_emits_gap_first() -> None:
    under_test = await seeded_album_session()

    await gap_at(under_test, now=10.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=18.0
    )

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "playback_ended"]


async def test_rejected_weak_identification_leaves_the_playhead_alone() -> None:
    def _reading(i: int) -> Reading:
        return Reading(release=_SUITE, track=_SUITE.tracks[i - 1], title_similarity=0.9)

    under_test = fakes.album_session(
        reading=_reading(2), identification=replace(IDENTIFICATION, confidence=_WEAK)
    )
    under_test.playhead.seed(Readings(_reading(4)), IDENTIFICATION, now=0.0)

    assert not await identify_once(under_test, 0.0)
    assert tracked(under_test).track.position == "A4"


RELEASE = Release(
    discogs_id=1,
    title="Title",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
    ),
)
IDENTIFICATION = Identification(
    title="One",
    artist="Artist",
    release_title="Title",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)

_SUITE = Release(
    discogs_id=1,
    title="Title",
    artist="Artist",
    tracks=tuple(
        Track(position=f"A{i}", index=i, title=f"T{i}", duration_ms=200_000)
        for i in range(1, 5)
    ),
)
_WEAK = 31
"""Above min_confidence_in_collection (25), below min_confidence (50)."""


async def test_verified_same_guard_skipped_without_a_timing_model() -> None:
    under_test = await seeded_album_session()
    _strip_durations(under_test)
    under_test.playhead.mark_verified()

    await gap_at(under_test, now=100.0)
    await resume_at(under_test, now=104.0)

    assert under_test.identify_scheduler.pending_identify is not None


def _strip_durations(under_test: AlbumSessionUnderTest) -> None:
    release = replace(
        RELEASE, tracks=tuple(replace(x, duration_ms=None) for x in RELEASE.tracks)
    )
    under_test.playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=None),
        now=0.0,
    )


async def test_verified_same_guard_skipped_against_a_seeded_duration() -> None:
    under_test = await seeded_album_session()
    _seed_duration(under_test, 257_000)
    under_test.playhead.mark_verified()

    await gap_at(under_test, now=147.0)
    await resume_at(under_test, now=157.0)  # 61% of the seeded duration

    assert under_test.identify_scheduler.pending_identify is not None


async def test_a_gap_partway_into_a_track_of_unproven_length_is_presumed_a_rest(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    _seed_duration(under_test, 257_000)

    await gap_at(under_test, now=147.0)
    await resume_at(under_test, now=157.0)

    journal.close()
    (arbitrating,) = of_kind(journal_file, "gap.arbitrating")
    assert arbitrating["presumed_rest"] is True


async def test_a_gap_with_nothing_tracked_is_presumed_a_boundary(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(None)

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)

    journal.close()
    (arbitrating,) = of_kind(journal_file, "gap.arbitrating")
    assert arbitrating["presumed_rest"] is False


def _seed_duration(under_test: AlbumSessionUnderTest, duration_ms: int) -> None:
    """A duration-less tracklist, anchored by an identification that measured
    ``duration_ms``."""
    release = replace(
        RELEASE, tracks=tuple(replace(x, duration_ms=None) for x in RELEASE.tracks)
    )
    under_test.playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=duration_ms),
        now=0.0,
    )


async def test_advance_into_durationless_track_spends_its_identify() -> None:
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    under_test = await seeded_album_session()
    under_test.playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=0.0,
    )

    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=203.0)

    assert tracked(under_test).track.position == "A2"
    assert under_test.identify_scheduler.pending_identify is not None
    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]


async def test_identified_duration_on_the_tracked_track_reaches_the_sinks() -> None:
    release = replace(
        RELEASE,
        tracks=(RELEASE.tracks[0], replace(RELEASE.tracks[1], duration_ms=None)),
    )
    under_test = fakes.album_session(
        reading=Reading(release=release, track=release.tracks[1], title_similarity=0.9),
        identification=replace(
            IDENTIFICATION, title="Two", duration_ms=180_000, play_offset_ms=12_000
        ),
    )
    under_test.playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=0.0,
    )
    await _already_playing(under_test)
    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=203.0)
    under_test.sink.sent.clear()
    under_test.sink.received.clear()

    await poll_identify(under_test, now=215.0)

    assert [kind for kind, _ in under_test.sink.sent] == ["track_identified"]
    assert now_playing_of(under_test.sink, 0).track.duration_ms == 180_000
    event = under_test.sink.received[0]
    assert isinstance(event, TrackIdentified)
    assert not event.corrects


async def test_identification_confirming_a_timed_track_tells_the_sinks_nothing() -> (
    None
):
    reading = Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9)
    under_test = fakes.album_session(reading=reading, identification=IDENTIFICATION)
    under_test.playhead.seed(Readings(reading), IDENTIFICATION, now=0.0)
    await _already_playing(under_test)

    assert await identify_once(under_test, now=100.0)

    assert under_test.sink.sent == []


async def test_identify_attempts_back_off_and_send_longer_clips() -> None:
    source = fakes.ClipLoggingSource()
    under_test = failing_album_session(audio_source=source)
    await _already_playing(under_test)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    attempted = await _poll_every_due(under_test)

    assert attempted == [12.0, 30.0, 54.0, 84.0, 120.0, 162.0]
    assert source.requested == [12.0] + [20.0] * 5


async def test_an_attempt_after_a_resume_sends_only_what_played_since() -> None:
    source = fakes.ClipLoggingSource()
    under_test = failing_album_session(audio_source=source)
    await transition_at(
        under_test, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0
    )
    await transition_at(
        under_test, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0
    )
    await under_test.album_session.step(12.0)
    await gap_at(under_test, now=13.0)
    resumed_at, sent_at = 23.0, 35.0
    await resume_at(under_test, now=resumed_at)

    await under_test.album_session.step(sent_at)

    assert source.requested[-1] <= sent_at - resumed_at


async def test_attempt_spacing_stops_growing_at_the_cap() -> None:
    under_test = failing_album_session()
    under_test.config.identify.max_attempts = 12
    await _already_playing(under_test)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    attempted = await _poll_every_due(under_test)
    gaps = [later - earlier for earlier, later in pairwise(attempted)]

    assert max(gaps) == 45.0
    assert gaps[-1] == 45.0


async def _poll_every_due(under_test: AlbumSessionUnderTest) -> list[float]:
    """When each attempt came due, polling until the scheduler gives up."""
    attempted: list[float] = []
    for _ in range(under_test.config.identify.max_attempts):
        scheduled = under_test.identify_scheduler.pending_identify
        if scheduled is None:
            break
        attempted.append(scheduled.due)
        await poll_identify(under_test, scheduled.due)
    pending_identify = under_test.identify_scheduler.pending_identify
    assert pending_identify is None or pending_identify.late
    return attempted


async def test_flapping_quiet_cannot_keep_re_spending_identify_attempts() -> None:
    under_test = failing_album_session()
    under_test.playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=0.0,
    )
    await _already_playing(under_test)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    calls = 0
    while under_test.identify_scheduler.pending_identify is not None and calls < 20:
        now = pending_identify(under_test).due
        await under_test.album_session.step(now)
        calls += 1
        await gap_at(under_test, now=now + 1.0)
        await resume_at(under_test, now=now + 2.0)

    assert calls == under_test.config.identify.max_attempts


async def test_an_identification_that_errored_before_being_dropped_is_journaled(
    journal_file: Path,
) -> None:
    under_test = fakes.album_session(identifier=_BrokenIdentifier())
    under_test.identify_scheduler.submit(0.0, music_since=0.0, preferred_track_ref=None)
    await settle(under_test)

    under_test.identify_scheduler.interrupt(ScheduleReason.GAP)

    journal.close()
    failures = of_kind(journal_file, "offload.failed")
    assert [f["task"] for f in failures] == ["identify"]


class _BrokenIdentifier(FakeIdentifier):
    def __init__(self) -> None:
        super().__init__(None)

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        raise RuntimeError("boom")


def failing_album_session(
    audio_source: AudioSource | None = None,
) -> AlbumSessionUnderTest:
    return fakes.album_session(identification=None, audio_source=audio_source)


async def test_a_slow_answer_anchors_the_track_where_the_clip_was_taken() -> None:
    captured_at, round_trip_s = 40.0, 9.0
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=30_000)
    )

    under_test.identify_scheduler.schedule(
        captured_at, ScheduleReason.NEEDLE_DOWN, delay=0.0
    )
    await under_test.album_session.step(captured_at)
    await settle(under_test)
    await under_test.album_session.step(captured_at + round_trip_s)

    assert tracked(under_test).started_at == captured_at - 30.0


async def test_the_seed_lands_where_the_match_ended_not_where_the_clip_did() -> None:
    captured_at, unmatched_s = 40.0, 2.5
    clip_s = Config().audio.max_clip_s
    under_test = await unseeded_album_session(
        replace(
            IDENTIFICATION,
            play_offset_ms=30_000,
            clip_end_ms=int((clip_s - unmatched_s) * 1000),
        )
    )

    under_test.identify_scheduler.schedule(
        captured_at, ScheduleReason.NEEDLE_DOWN, delay=0.0
    )
    await under_test.album_session.step(captured_at)
    await settle(under_test)
    await under_test.album_session.step(captured_at + 1.0)

    assert tracked(under_test).started_at == captured_at - unmatched_s - 30.0


async def test_untracked_gap_dropped_when_identified_track_predates_it() -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=27_000)
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(
        under_test, 50.0
    )  # starts the track at 50 - 27 = 23, before the gap

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_identified"]
    assert now_playing_of(under_test.sink, 0).track.title == "One"


async def test_untracked_gap_emitted_when_identified_track_starts_after_it() -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000)
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(
        under_test, 50.0
    )  # starts the track at 50 - 12 = 38, after the gap

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(under_test.sink, 2).track.title == "One"


async def test_untracked_gap_settled_when_arbitration_runs_out_of_patience() -> None:
    under_test = await unseeded_album_session(None)

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(under_test, 49.0)
    await poll_identify(under_test, 67.0)
    await poll_identify(under_test, 91.0)  # the third attempt flushes the held gap

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started"]
    assert under_test.identify_scheduler.pending_identify is not None


@pytest.mark.parametrize("gap_began", [140.0, 201.0], ids=["70%", "past the end"])
async def test_seeded_boundary_gap_dropped_when_the_same_track_is_confirmed(
    gap_began: float,
) -> None:
    under_test = await unseeded_album_session(IDENTIFICATION)
    _seeded_from_the_fingerprint(under_test.playhead)

    await gap_at(under_test, now=gap_began)
    await resume_at(under_test, now=gap_began + 4.0)
    await poll_identify(under_test, gap_began + 16.0)

    assert under_test.sink.sent == []
    assert tracked(under_test).track.index == 1


@pytest.mark.parametrize("gap_began", [140.0, 201.0], ids=["70%", "past the end"])
async def test_seeded_boundary_gap_emitted_when_the_next_track_is_found(
    gap_began: float,
) -> None:
    under_test = await unseeded_album_session(
        IDENTIFICATION, found_track=RELEASE.tracks[1]
    )
    _seeded_from_the_fingerprint(under_test.playhead)

    await gap_at(under_test, now=gap_began)
    await resume_at(under_test, now=gap_began + 4.0)
    await poll_identify(under_test, gap_began + 16.0)

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(under_test.sink, 2).track.title == "Two"


async def test_an_unanswered_gap_past_a_tracks_end_is_announced_with_the_next() -> None:
    under_test = await _unanswered_past_the_first_tracks_end()

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "track_started", "track_identified"]
    assert now_playing_of(under_test.sink, 2).track.title == "Two"


async def test_a_weak_identification_of_the_track_before_corrects_an_assumed_one() -> (
    None
):
    under_test = await _unanswered_past_the_first_tracks_end()
    under_test.sink.received.clear()

    await _answered(under_test, _UNTIMED.tracks[0], confidence=_WEAK)

    (corrected,) = _identified(under_test)
    assert corrected.corrects
    assert corrected.now_playing.track.title == "One"


async def test_a_track_before_an_assumed_one_is_timed_once_that_is_identified(
    tmp_path: Path,
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await _unanswered_past_the_first_tracks_end(duration_cache)
    assumed_ms = duration_cache.observed_ms(1, "A1")

    await _answered(under_test, _UNTIMED.tracks[1], play_offset_ms=84_000)

    assert assumed_ms is None
    assert duration_cache.observed_ms(1, "A1") == 205_000


async def test_a_track_wrongly_assumed_over_is_still_timed(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await _unanswered_past_the_first_tracks_end(duration_cache)

    await _answered(under_test, _UNTIMED.tracks[0], play_offset_ms=289_000)
    await _identified_by_overrun(under_test, 400.0, title="Two", play_offset_ms=100_000)

    # The attempts are sent at different speeds, which scale the play offsets.
    assert duration_cache.observed_ms(1, "A1") == pytest.approx(300_000, abs=2_000)


async def test_an_assumed_track_starts_at_the_first_music_after_the_gap() -> None:
    under_test = await unseeded_album_session(None)
    _seeded_from_the_fingerprint(under_test.playhead)
    await gap_at(under_test, now=201.0)
    await resume_at(under_test, now=205.0)
    await gap_at(under_test, now=210.0)  # a dip in the next track
    await resume_at(under_test, now=215.0)

    for attempt_at in (227.0, 245.0, 269.0):
        await poll_identify(under_test, attempt_at)

    assert tracked(under_test).track.title == "Two"
    assert tracked(under_test).started_at == 205.0


async def _unanswered_past_the_first_tracks_end(
    duration_cache: DurationCache | None = None,
) -> AlbumSessionUnderTest:
    """Track One identified from 0 s as 200 s long, then a gap at 201 s and a resume
    at 205 s that three attempts leave unanswered."""
    under_test = fakes.album_session(
        reading=Reading(
            release=_UNTIMED, track=_UNTIMED.tracks[0], title_similarity=0.9
        ),
        identification=replace(IDENTIFICATION, play_offset_ms=12_000),
        duration_cache=duration_cache,
    )
    await _already_playing(under_test)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)
    under_test.sink.received.clear()
    under_test.identifier.identification = None
    await gap_at(under_test, now=201.0)
    await resume_at(under_test, now=205.0)
    for attempt_at in (217.0, 235.0, 259.0):
        await poll_identify(under_test, attempt_at)
    return under_test


async def _answered(
    under_test: AlbumSessionUnderTest,
    track: Track,
    *,
    confidence: float = 90,
    play_offset_ms: int = 0,
) -> None:
    under_test.identifier.identification = replace(
        IDENTIFICATION,
        title=track.title,
        confidence=confidence,
        play_offset_ms=play_offset_ms,
    )
    under_test.collection.readings = (
        Reading(
            release=_UNTIMED, track=track, title_similarity=0.9, artist_similarity=1.0
        ),
    )
    await poll_identify(under_test, 289.0)


async def test_seeded_mid_track_gap_dropped_when_nothing_is_identified() -> None:
    under_test = await unseeded_album_session(None)
    _seeded_from_the_fingerprint(under_test.playhead)

    await gap_at(under_test, now=140.0)
    await resume_at(under_test, now=144.0)
    await poll_identify(under_test, 156.0)
    await poll_identify(under_test, 174.0)
    await poll_identify(under_test, 198.0)

    assert under_test.sink.sent == []


async def test_seeded_mid_track_gap_is_dropped_by_the_next_silence() -> None:
    under_test = await unseeded_album_session(None)
    _seeded_from_the_fingerprint(under_test.playhead)
    await gap_at(under_test, now=140.0)
    await resume_at(under_test, now=144.0)

    await gap_at(under_test, now=150.0)
    under_test.turntable.emit(
        TurntableTransition(TurntableState.SILENCE, TurntableState.IDLE)
    )
    await under_test.album_session.step(152.0)

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "playback_ended"]


def _seeded_from_the_fingerprint(playhead: Playhead, index: int = 1) -> None:
    track = _UNTIMED.tracks[index - 1]
    playhead.seed(
        Readings(Reading(release=_UNTIMED, track=track, title_similarity=0.9)),
        replace(IDENTIFICATION, duration_ms=200_000),
        now=0.0,
    )


_UNTIMED = replace(
    RELEASE, tracks=tuple(replace(track, duration_ms=None) for track in RELEASE.tracks)
)


async def test_spurious_gap_resumes_the_interrupted_identify_on_its_attempts_left() -> (
    None
):
    under_test = await seeded_album_session()
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    under_test.identify_scheduler.rejected(0.0, tracking=True)

    await gap_at(under_test, now=10.0)
    await resume_at(under_test, now=15.0)

    assert pending_identify(under_test).due == 15.0 + 12.0
    assert pending_identify(under_test).attempts == 1


async def test_boundary_identification_records_observed_duration(
    tmp_path: Path,
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000), duration_cache=duration_cache
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    under_test.identifier.identification = replace(
        IDENTIFICATION, title="Two", play_offset_ms=0
    )
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    under_test.identify_scheduler.schedule(205.0, ScheduleReason.OVERRUN, delay=0.0)
    await poll_identify(under_test, 205.0)

    assert duration_cache.observed_ms(1, "A1") == 205_000


@pytest.mark.parametrize(
    ("needle_down_at", "observed_ms"),
    [(-0.5, 208_000), (-3.0, 205_000)],
    ids=["dropped into the track", "dropped on the lead-in"],
)
async def test_a_needle_drop_s_lead_in_is_left_out_of_the_first_track(
    tmp_path: Path, needle_down_at: float, observed_ms: int
) -> None:
    # The fingerprint anchors track One 3 s before the music, which began at 0 s.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = fakes.album_session(
        reading=Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
        identification=replace(IDENTIFICATION, play_offset_ms=15_000),
        duration_cache=duration_cache,
    )
    await transition_at(
        under_test, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=needle_down_at
    )
    await transition_at(
        under_test, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=0.0
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    await _identified_by_overrun(under_test, 205.0, title="Two", play_offset_ms=0)

    assert duration_cache.observed_ms(1, "A1") == observed_ms


async def test_a_next_track_anchored_inside_the_gap_closes_the_span(
    tmp_path: Path,
) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await _identified_across_a_gap(
        duration_cache, next_play_offset_ms=15_000
    )

    assert tracked(under_test).track.title == "Two"
    assert duration_cache.observed_ms(1, "A1") == 160_000


async def test_a_next_track_anchored_while_the_last_still_played_measures_nothing(
    tmp_path: Path,
) -> None:
    # An edit with a 60 s intro this pressing lacks places track Two's start
    # 38 s before track One went quiet.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await _identified_across_a_gap(
        duration_cache, next_play_offset_ms=60_000
    )

    assert tracked(under_test).track.title == "Two"
    assert duration_cache.observed_ms(1, "A1") is None


async def _identified_across_a_gap(
    duration_cache: DurationCache, *, next_play_offset_ms: int
) -> AlbumSessionUnderTest:
    """Track One identified at its start, a gap at 150 s and a resume at 160
    s in the verify band, answered by an identification of track Two at
    ``next_play_offset_ms`` into the clip taken at 172 s."""
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000), duration_cache=duration_cache
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    await gap_at(under_test, now=150.0)
    await resume_at(under_test, now=160.0)
    under_test.identifier.identification = replace(
        IDENTIFICATION, title="Two", play_offset_ms=next_play_offset_ms
    )
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    await poll_identify(under_test, 172.0)
    return under_test


async def test_a_rest_before_the_first_seed_ends_no_track(tmp_path: Path) -> None:
    # A silence at 27 s is a rest inside the track the identification anchors
    # at 5 s, so the span it starts is anchored all the same.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=45_000), duration_cache=duration_cache
    )
    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(under_test, 50.0)
    assert tracked(under_test).started_at == 5.0

    await _identified_by_overrun(under_test, 210.0, title="Two", play_offset_ms=0)

    assert duration_cache.observed_ms(1, "A1") == 205_000


async def _identified_by_overrun(
    under_test: AlbumSessionUnderTest, now: float, *, title: str, play_offset_ms: int
) -> None:
    under_test.identifier.identification = replace(
        IDENTIFICATION, title=title, play_offset_ms=play_offset_ms
    )
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    under_test.identify_scheduler.schedule(now, ScheduleReason.OVERRUN, delay=0.0)
    await poll_identify(under_test, now)


async def test_a_rest_in_the_next_track_is_not_the_silence_that_ended_the_last(
    tmp_path: Path,
) -> None:
    # Two pressings keep the readings unsettled, so each gap asks to
    # reidentify: the real boundary at 150 s and a rest inside track Two at
    # 190 s. The answer anchors Two at 160 s, on the boundary.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000), duration_cache=duration_cache
    )
    under_test.collection.readings = (
        first_track_of(RELEASE),
        first_track_of(replace(RELEASE, discogs_id=2)),
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)
    assert not under_test.playhead.settled
    await gap_at(under_test, now=150.0)
    await resume_at(under_test, now=160.0)
    await gap_at(under_test, now=190.0)
    await resume_at(under_test, now=193.0)

    under_test.identifier.identification = replace(
        IDENTIFICATION, title="Two", play_offset_ms=45_000
    )
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    await poll_identify(under_test, 205.0)

    assert tracked(under_test).started_at == 160.0
    assert duration_cache.observed_ms(1, "A1") == 160_000


async def test_a_local_advance_measures_the_track_up_to_the_next_ones_start(
    tmp_path: Path,
) -> None:
    # The advance anchors track Two where the music resumed, so One's span
    # takes in the gap, as it does when an identification anchors Two.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000), duration_cache=duration_cache
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=204.0)

    assert duration_cache.observed_ms(1, "A1") == 204_000


async def test_a_track_seeded_in_a_continued_gap_is_measured_across_that_gap(
    tmp_path: Path,
) -> None:
    # An arbitrating call outlives a second gap, which continues the hold, and
    # anchors track One at -150 s: the music after the second gap, 206 s in, is
    # where track Two starts.
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=199_000), duration_cache=duration_cache
    )
    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await under_test.album_session.step(49.0)
    await gap_at(under_test, now=52.0)
    await settle(under_test)
    await under_test.album_session.step(53.0)
    assert tracked(under_test).started_at == -150.0

    await resume_at(under_test, now=56.0)

    assert tracked(under_test).track.title == "Two"
    assert duration_cache.observed_ms(1, "A1") == 206_000


async def test_run_out_blip_reverting_to_playing_emits_nothing() -> None:
    under_test = await seeded_album_session()

    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.RUN_OUT, now=100.0
    )
    await transition_at(
        under_test, TurntableState.RUN_OUT, TurntableState.PLAYING, now=105.0
    )

    assert under_test.sink.sent == []


async def test_run_out_surviving_its_window_is_announced() -> None:
    under_test = await seeded_album_session()

    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.RUN_OUT, now=100.0
    )
    await under_test.album_session.step(111.0)  # 11 s in, under RUN_OUT_SETTLE_S (12)
    await under_test.album_session.step(112.5)

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended"]


async def test_an_answer_while_a_run_out_is_held_decides_whether_the_record_ended() -> (
    None
):
    two_sided = replace(
        RELEASE, tracks=(*RELEASE.tracks, Track(position="B1", title="Three"))
    )
    under_test = await seeded_album_session(release=two_sided)
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.RUN_OUT, now=100.0
    )

    under_test.playhead.seed(
        Readings(
            Reading(release=two_sided, track=two_sided.tracks[2], title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=105.0,
    )
    await under_test.album_session.step(112.5)  # past RUN_OUT_SETTLE_S (12)

    (track_ended,) = under_test.sink.received
    assert isinstance(track_ended, TrackEnded)
    assert track_ended.record_ended


async def test_music_after_a_settled_run_out_is_another_playback() -> None:
    under_test = await seeded_album_session()
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.RUN_OUT, now=100.0
    )
    await under_test.album_session.step(112.5)  # past RUN_OUT_SETTLE_S (12)
    under_test.sink.received.clear()

    await transition_at(
        under_test, TurntableState.RUN_OUT, TurntableState.PLAYING, now=118.0
    )

    assert [kind for kind, _ in under_test.sink.sent] == [
        "playback_ended",
        "playback_started",
        "track_started",
    ]
    ended = under_test.sink.received[0]
    assert isinstance(ended, PlaybackEnded)
    assert isinstance(ended.ending, RecordEnded)
    assert under_test.playhead.now_playing is None
    assert pending_identify(under_test).due == 118.0 + 12.0


async def test_second_gap_while_holding_drops_the_resume_and_keeps_the_gap() -> None:
    under_test = await unseeded_album_session(None)

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await gap_at(under_test, now=40.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=50.0
    )

    states = [kind for kind, _ in under_test.sink.sent]
    assert states == ["track_ended", "playback_ended"]


async def test_a_record_not_in_the_collection_asks_for_its_new_additions() -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )

    identified = await identify_once(under_test, 0.0)

    assert not identified
    assert collection.requests == 1


async def test_a_track_not_in_the_collection_ends_with_what_it_was_identified_as() -> (
    None
):
    under_test = await album_session_over(
        _GrowingCollection(), _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)

    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.STOPPED, now=3.0
    )

    [track_ended] = [
        event for event in under_test.sink.received if isinstance(event, TrackEnded)
    ]
    assert track_ended.identified_as == IdentifiedAs(
        artist=IDENTIFICATION.artist,
        title=IDENTIFICATION.title,
        duration_ms=IDENTIFICATION.duration_ms,
    )


async def test_a_weak_answer_not_in_the_collection_asks_for_its_new_additions() -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(replace(IDENTIFICATION, confidence=_WEAK))
    )

    await identify_once(under_test, 0.0)

    assert collection.requests == 1


async def test_a_weak_answer_not_in_the_collection_is_not_what_the_track_ends_as() -> (
    None
):
    under_test = await album_session_over(
        _GrowingCollection(),
        _CountingIdentifier(replace(IDENTIFICATION, confidence=_WEAK)),
    )
    await identify_once(under_test, 0.0)

    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.STOPPED, now=3.0
    )

    [track_ended] = [
        event for event in under_test.sink.received if isinstance(event, TrackEnded)
    ]
    assert track_ended.identified_as is None


async def test_a_weak_answer_for_a_record_the_fetch_turns_up_is_accepted() -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(replace(IDENTIFICATION, confidence=_WEAK))
    )
    await identify_once(under_test, 0.0)

    collection.finds_the_release(replace(BOUGHT_TODAY, artist_similarity=1.0))
    await look_again_at(under_test, now=5.0)

    assert tracked(under_test).track.title == "One"


async def test_a_track_identified_while_the_gap_before_it_is_held_keeps_its_name() -> (
    None
):
    identifier = _CountingIdentifier(IDENTIFICATION)
    under_test = await album_session_over(_GrowingCollection(), identifier)
    await identify_once(under_test, 0.0)

    await gap_at(under_test, now=200.0)
    await resume_at(under_test, now=205.0)
    identifier.identification = replace(IDENTIFICATION, title="Two")
    await identify_once(under_test, 230.0)
    identifier.identification = None
    await identify_once(under_test, 260.0)
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.STOPPED, now=400.0
    )

    assert [
        event.identified_as and event.identified_as.title
        for event in under_test.sink.received
        if isinstance(event, TrackEnded)
    ] == ["One", "Two"]


async def test_a_record_the_fetch_turns_up_is_found_without_identifying_again() -> None:
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENTIFICATION)
    under_test = await album_session_over(collection, identifier)
    await identify_once(under_test, 0.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=5.0)

    assert tracked(under_test).track.title == "One"
    assert [kind for kind, _ in under_test.sink.sent] == ["track_identified"]
    assert identifier.calls == 1


async def test_a_record_the_fetch_turns_up_starts_where_the_clip_was_taken() -> None:
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENTIFICATION)
    under_test = await album_session_over(collection, identifier)
    await identify_once(under_test, 0.0)
    first_time_under_test = await album_session_over(
        FakeCollection(BOUGHT_TODAY), _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(first_time_under_test, 0.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=5.0)

    assert identifier.calls == 1
    assert tracked(under_test).started_at == tracked(first_time_under_test).started_at


async def test_nothing_is_looked_up_again_while_the_collection_is_unchanged() -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)

    collection.add(BOUGHT_TODAY)
    await look_again_at(under_test, now=5.0)

    assert under_test.playhead.now_playing is None
    assert under_test.sink.sent == []


@pytest.mark.parametrize("ended_in", [TurntableState.IDLE, TurntableState.STOPPED])
async def test_a_held_identification_is_dropped_once_playback_ends(
    ended_in: TurntableState,
) -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)

    await transition_at(under_test, TurntableState.PLAYING, ended_in, now=3.0)
    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=5.0)

    assert under_test.playhead.now_playing is None
    assert _identified(under_test) == []


async def test_a_span_begun_in_a_settled_run_out_ends_with_its_playback(
    journal_file: Path,
) -> None:
    collection = _GrowingCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.RUN_OUT, now=100.0
    )
    await under_test.album_session.step(112.0)
    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=115.0)

    await transition_at(
        under_test, TurntableState.RUN_OUT, TurntableState.PLAYING, now=120.0
    )

    journal.close()
    discarded = [
        entry["reason"]
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "duration.discarded")
    ]
    assert discarded == ["no_boundary"]


async def test_a_refused_request_holds_no_identification_to_look_up_again() -> None:
    collection = _GrowingCollection(accepts_requests=False)
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=5.0)

    assert under_test.playhead.now_playing is None
    assert under_test.sink.sent == []


async def test_a_refusal_spends_no_identify_attempts() -> None:
    under_test, _ = await refused_album_session(600.0)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    for now in (12.0, 700.0, 1400.0):
        await poll_identify(under_test, now)

    assert pending_identify(under_test).attempts == 0


async def test_a_refusal_waits_out_what_the_service_asked_for() -> None:
    under_test, _ = await refused_album_session(60.0)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)

    await poll_identify(under_test, 12.0)

    assert pending_identify(under_test).due == 72.0


async def test_polls_inside_a_cool_off_ask_nothing() -> None:
    under_test, identifier = await refused_album_session(60.0)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    await poll_identify(under_test, 13.0)
    await poll_identify(under_test, 71.0)

    assert identifier.calls == 1


async def test_identification_resumes_once_the_service_answers_again() -> None:
    under_test, identifier = await refused_album_session(60.0)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)

    identifier.answers_again()
    await poll_identify(under_test, 72.0)

    assert identifier.calls == 2
    assert pending_identify(under_test).attempts == 1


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
            return Refused(retry_after_s=self.retry_after_s)
        return await super().identify(wav)


async def refused_album_session(
    retry_after_s: float,
) -> tuple[AlbumSessionUnderTest, _RefusingIdentifier]:
    identifier = _RefusingIdentifier(retry_after_s)
    under_test = fakes.album_session(identifier=identifier)
    await _already_playing(under_test)
    return under_test, identifier


async def test_advancing_onto_the_last_track_does_not_end_the_side() -> None:
    under_test = await seeded_album_session(
        release=_UNTIMED_LAST, reading=first_track_of(_UNTIMED_LAST)
    )

    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=203.0)

    endings = [e for e in under_test.sink.received if isinstance(e, TrackEnded)]
    assert endings
    assert [e.side_ended for e in endings] == [False]


BOUGHT_TODAY = Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9)

_UNTIMED_LAST = Release(
    discogs_id=2,
    title="EP",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=None),
    ),
)


async def test_a_held_gap_is_reported_as_of_when_the_track_ended() -> None:
    ended_at = datetime(2026, 8, 8, 1, 0, 0, tzinfo=UTC)
    settled_at = datetime(2026, 8, 8, 1, 0, 24, tzinfo=UTC)
    clock = SimpleNamespace(now=ended_at)
    under_test = await seeded_album_session(
        reading=first_track_of(RELEASE), wall_clock=lambda: clock.now
    )

    await gap_at(under_test, now=199.0)
    clock.now = settled_at
    await resume_at(under_test, now=203.0)

    endings = [e for e in under_test.sink.received if isinstance(e, TrackEnded)]
    assert endings
    assert endings[0].occurred_at == ended_at


async def test_a_held_resume_starts_the_track_when_the_music_came_back() -> None:
    quiet_at = datetime(2026, 9, 11, 17, 21, 5, tzinfo=UTC)
    music_at = datetime(2026, 9, 11, 17, 21, 9, tzinfo=UTC)
    settled_at = datetime(2026, 9, 11, 17, 22, 12, tzinfo=UTC)
    clock = SimpleNamespace(now=quiet_at)
    under_test = fakes.album_session(
        reading=Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
        identification=replace(IDENTIFICATION, play_offset_ms=12_000),
        wall_clock=lambda: clock.now,
    )
    await _already_playing(under_test)

    await gap_at(under_test, now=27.0)
    clock.now = music_at
    await resume_at(under_test, now=37.0)
    clock.now = settled_at
    await poll_identify(under_test, 50.0)

    endings = [e for e in under_test.sink.received if isinstance(e, TrackEnded)]
    starts = [e for e in under_test.sink.received if isinstance(e, TrackStarted)]
    assert [e.occurred_at for e in endings] == [quiet_at]
    assert [e.occurred_at for e in starts] == [music_at]


async def test_a_seed_landing_in_the_silence_keeps_its_anchor_and_is_measured(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=20_000)
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0, music_since=33.5)
    await poll_identify(under_test, 50.0)  # start at 30, 3.5 s before the attack

    assert tracked(under_test).started_at == 30.0
    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [3500]


async def test_a_seed_confirming_an_advance_is_measured_against_the_silence_crossed(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000)
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)
    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=204.0, music_since=203.0)
    under_test.identifier.identification = replace(
        IDENTIFICATION, title="Two", play_offset_ms=15_000
    )
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    under_test.identify_scheduler.schedule(
        204.0, PlayheadAsk.ADVANCED_WITHOUT_DURATION, delay=0.0
    )

    await poll_identify(under_test, 215.0)  # start at 200, 3 s before the attack

    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [None, 3000]


async def test_a_seed_naming_another_track_is_not_measured_against_an_advance(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000)
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)
    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=204.0, music_since=203.0)
    under_test.identifier.identification = replace(
        IDENTIFICATION, play_offset_ms=203_000
    )
    under_test.identify_scheduler.schedule(204.0, PlayheadAsk.VERIFY, delay=0.0)

    await poll_identify(under_test, 215.0)  # One again, still from 12 s

    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_silence_ms") for entry in seeded] == [None, None]


async def test_a_silence_is_measured_only_against_its_own_playback(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=20_000)
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(under_test, 50.0)

    under_test.identifier.identification = replace(
        IDENTIFICATION, play_offset_ms=65_000
    )
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.STOPPED, now=60.0
    )
    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.IDLE, now=70.0
    )
    await transition_at(
        under_test, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=80.0
    )
    await transition_at(
        under_test, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=81.0
    )
    under_test.identify_scheduler.schedule(81.0, ScheduleReason.NEEDLE_DOWN, delay=0.0)
    await poll_identify(under_test, 95.0)

    # A side ending rotates the journal, so the seeds are across its files.
    seeded = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "playhead.seeded")
    ]
    assert [entry.get("before_music_ms") for entry in seeded] == [7000, None]


async def test_a_gap_settling_into_the_run_out_ends_the_side() -> None:
    under_test = await seeded_album_session()
    under_test.sink.received.clear()

    await gap_at(under_test, now=199.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.RUN_OUT, now=216.0
    )
    await under_test.album_session.step(229.0)  # past RUN_OUT_SETTLE_S (12) after 216

    endings = [e for e in under_test.sink.received if isinstance(e, TrackEnded)]
    assert [e.side_ended for e in endings] == [True]


async def test_a_held_identification_waits_out_a_fetch_that_found_nothing() -> None:
    collection, identifier = _GrowingCollection(), _CountingIdentifier(IDENTIFICATION)
    under_test = await album_session_over(collection, identifier)
    await identify_once(under_test, 0.0)
    collection.finds_nothing_new()
    await look_again_at(under_test, now=5.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=10.0)

    assert tracked(under_test).track.title == "One"
    assert identifier.calls == 1


class _GrowingCollection(FakeCollection):
    def __init__(self, *, accepts_requests: bool = True):
        super().__init__(None, accepts_requests=accepts_requests)

    def finds_the_release(self, reading: Reading) -> None:
        self.add(reading)
        self._generation += 1

    def add(self, reading: Reading) -> None:
        self.readings = (reading,)

    def finds_nothing_new(self) -> None:
        self._generation += 1


async def test_a_later_answer_is_held_against_a_fetch_already_promised() -> None:
    collection = _RateLimitedCollection()
    identifier = _CountingIdentifier(IDENTIFICATION)
    under_test = await album_session_over(collection, identifier)
    await identify_once(under_test, 0.0)
    identifier.identification = replace(IDENTIFICATION, play_offset_ms=5_000)
    await identify_once(under_test, 100.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=105.0)

    assert tracked(under_test).started_at == 95.0


async def test_a_weak_answer_leaves_a_confident_one_held() -> None:
    identifier = _CountingIdentifier(IDENTIFICATION)
    collection = _GrowingCollection()
    under_test = await album_session_over(collection, identifier)
    await identify_once(under_test, 0.0)
    identifier.identification = replace(
        IDENTIFICATION, artist="Someone Else", title="Other", confidence=_WEAK
    )
    await identify_once(under_test, 100.0)

    collection.finds_the_release(BOUGHT_TODAY)
    await look_again_at(under_test, now=105.0)

    assert tracked(under_test).track.title == "One"


def tracked(under_test: AlbumSessionUnderTest) -> NowPlaying:
    now_playing = under_test.playhead.now_playing
    assert now_playing is not None
    return now_playing


async def look_again_at(under_test: AlbumSessionUnderTest, now: float) -> None:
    await under_test.album_session.step(now)
    await under_test.held_identification.wait_for_answer()
    await under_test.album_session.step(now)


class _RateLimitedCollection(_GrowingCollection):
    """Accepts one request, as the live collection does inside its interval."""

    def request_additions(self) -> int | None:
        accepted = super().request_additions()
        return accepted if self.requests == 1 else None


async def test_a_re_drop_from_stopped_begins_a_new_playback() -> None:
    under_test = await seeded_album_session()
    generation = under_test.session_generation.value
    await gap_at(under_test, now=100.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=108.0
    )
    under_test.sink.received.clear()

    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.NEEDLE_DOWN, now=112.0
    )
    await transition_at(
        under_test, TurntableState.NEEDLE_DOWN, TurntableState.PLAYING, now=114.0
    )

    assert [kind for kind, _ in under_test.sink.sent] == [
        "playback_started",
        "track_started",
    ]
    assert under_test.playhead.now_playing is None
    assert under_test.session_generation.value != generation
    assert under_test.identify_scheduler.pending_identify is not None


async def test_a_re_drop_from_stopped_holds_the_journal_for_what_plays_next(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    await gap_at(under_test, now=100.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=108.0
    )

    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.NEEDLE_DOWN, now=112.0
    )

    journal.close()
    held = [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "journal.held")
    ]
    assert len(held) == 2


async def test_a_re_drop_leaves_the_record_before_in_its_own_file(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    journal.identified(_named_release(1, "Before"))
    await gap_at(under_test, now=100.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=108.0
    )
    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.NEEDLE_DOWN, now=112.0
    )

    journal.identified(_named_release(2, "After"))

    journal.close()
    (before,) = journal_file.parent.glob("*-before.jsonl")
    assert of_kind(before, "playhead.reset") != []


def _named_release(release_id: int, title: str) -> journal.NamedRelease:
    return journal.NamedRelease(
        release_id=release_id, artist=None, title=title, side="A", track_index=1
    )


async def test_giving_up_after_an_interrupted_call_stops_asking(
    journal_file: Path,
) -> None:
    under_test = await _given_up_on_a_track()

    assert under_test.identify_scheduler.pending_identify is None
    assert journal.path() == journal_file


async def test_a_failed_late_attempt_keeps_the_journal_held(
    journal_file: Path,
) -> None:
    under_test = failing_album_session()
    await _already_playing(under_test)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await _poll_every_due(under_test)

    await poll_identify(under_test, pending_identify(under_test).due)

    assert journal.path() == journal_file


async def test_one_more_failed_answer_after_giving_up_splits_the_journal(
    journal_file: Path,
) -> None:
    under_test = await _given_up_on_a_track()
    under_test.identifier.identification = None

    assert not await identify_once(under_test, 30.0)

    assert journal.path() != journal_file


async def test_a_playback_given_up_on_splits_the_journal_when_it_ends(
    journal_file: Path,
) -> None:
    under_test = await _given_up_on_a_track()

    await gap_at(under_test, now=20.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=28.0
    )
    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.IDLE, now=40.0
    )

    assert journal.path() != journal_file


async def test_a_refusal_after_giving_up_keeps_the_journal_held(
    journal_file: Path,
) -> None:
    identifier = _RefusingIdentifier(60.0)
    under_test = await _given_up_on_a_track(identifier)

    assert not await identify_once(under_test, 30.0)

    assert identifier.calls == 1
    assert journal.path() == journal_file


async def _given_up_on_a_track(
    identifier: FakeIdentifier | None = None,
) -> AlbumSessionUnderTest:
    under_test = await seeded_album_session(identifier=identifier)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    for _ in range(under_test.config.identify.max_attempts - 1):
        under_test.identify_scheduler.rejected(0.0, tracking=True)
    under_test.identify_scheduler.submit(
        5.0,
        music_since=0.0,
        preferred_track_ref=None,
        attempt=pending_identify(under_test).attempts,
    )
    await gap_at(under_test, now=10.0)  # the interrupted call spends the last attempt
    await resume_at(under_test, now=15.0)
    return under_test


async def test_a_playback_lifted_before_anything_was_asked_stays_in_the_file(
    journal_file: Path,
) -> None:
    under_test = await seeded_album_session()
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.SILENCE, now=9.0
    )
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.STOPPED, now=17.0
    )

    await transition_at(
        under_test, TurntableState.STOPPED, TurntableState.IDLE, now=25.0
    )

    journal.close()
    assert [path.name for path in journal_file.parent.glob("*.jsonl")] == [
        journal_file.name
    ]


async def test_arbitration_after_an_interrupted_call_keeps_its_attempts() -> None:
    under_test = await unseeded_album_session(None)
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    under_test.identify_scheduler.submit(
        12.0, music_since=0.0, preferred_track_ref=None
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)

    assert pending_identify(under_test).attempts == 1


async def test_a_verify_after_an_interrupted_call_keeps_its_attempts() -> None:
    under_test = await seeded_album_session()
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    under_test.identify_scheduler.submit(
        12.0, music_since=0.0, preferred_track_ref=None
    )

    await gap_at(under_test, now=145.0)
    await resume_at(under_test, now=150.0)  # 75% in: verified, not advanced

    assert pending_identify(under_test).attempts == 1


async def seeded_album_session(
    *,
    release: Release = RELEASE,
    reading: Reading | None = None,
    identifier: FakeIdentifier | None = None,
    wall_clock: Callable[[], datetime] | None = None,
) -> AlbumSessionUnderTest:
    under_test = fakes.album_session(
        reading=reading, identifier=identifier, wall_clock=wall_clock
    )
    under_test.playhead.seed(Readings(first_track_of(release)), IDENTIFICATION, now=0.0)
    await _already_playing(under_test)
    return under_test


def first_track_of(release: Release) -> Reading:
    return Reading(release=release, track=release.tracks[0], title_similarity=0.9)


def pending_identify(under_test: AlbumSessionUnderTest) -> PendingIdentify:
    assert under_test.identify_scheduler.pending_identify is not None
    return under_test.identify_scheduler.pending_identify


async def test_a_run_out_blip_settles_the_gap_held_before_it(tmp_path: Path) -> None:
    duration_cache = DurationCache(tmp_path / "durations.json")
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=12_000), duration_cache=duration_cache
    )
    under_test.identify_scheduler.schedule(0.0, ScheduleReason.NEEDLE_DOWN)
    await poll_identify(under_test, 12.0)
    await gap_at(under_test, now=100.0)
    await transition_at(
        under_test, TurntableState.SILENCE, TurntableState.RUN_OUT, now=110.0
    )
    await transition_at(
        under_test, TurntableState.RUN_OUT, TurntableState.PLAYING, now=115.0
    )

    await gap_at(under_test, now=199.0)
    await resume_at(under_test, now=204.0)

    assert duration_cache.observed_ms(1, "A1") == 204_000


async def test_a_held_resume_keeps_the_offset_of_when_the_music_came_back() -> None:
    under_test = await unseeded_album_session(
        replace(IDENTIFICATION, play_offset_ms=20_000)
    )

    await gap_at(under_test, now=27.0)
    await resume_at(under_test, now=37.0)
    await poll_identify(under_test, 50.0)  # the track started at 30

    (identified,) = [
        e for e in under_test.sink.received if isinstance(e, TrackIdentified)
    ]
    assert identified.now_playing.play_offset_ms == 7_000


async def test_the_journal_is_named_only_once_the_readings_settle(
    journal_file: Path,
) -> None:
    under_test = await unseeded_album_session(IDENTIFICATION)
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
        Reading(release=_TWIN, track=_TWIN.tracks[0], title_similarity=0.9),
    )
    await identify_once(under_test, 0.0)
    unsettled = _named(journal_file)

    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9),
    )
    under_test.identifier.identification = replace(IDENTIFICATION, title="Two")
    await identify_once(under_test, 200.0)

    journal.close()
    assert unsettled == []
    assert len(_named(journal_file)) == 1


def _named(journal_file: Path) -> list[dict[str, object]]:
    return [
        entry
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "journal.named")
    ]


async def test_a_second_look_that_raised_before_being_dropped_is_journaled(
    journal_file: Path,
) -> None:
    collection = _BreakableCollection()
    under_test = await album_session_over(
        collection, _CountingIdentifier(IDENTIFICATION)
    )
    await identify_once(under_test, 0.0)
    collection.breaks()
    await under_test.album_session.step(5.0)
    await under_test.held_identification.wait_for_answer()

    await under_test.held_identification.aclose()

    journal.close()
    failures = [
        entry["task"]
        for path in sorted(journal_file.parent.glob("*.jsonl"))
        for entry in of_kind(path, "offload.failed")
    ]
    assert failures == ["held_identification"]


async def album_session_over(
    collection: FakeCollection, identifier: FakeIdentifier
) -> AlbumSessionUnderTest:
    under_test = fakes.album_session(collection=collection, identifier=identifier)
    await _already_playing(under_test, music_since=-Config().audio.max_clip_s)
    return under_test


class _CountingIdentifier(FakeIdentifier):
    def __init__(self, identification: Identification | None):
        super().__init__(identification)
        self.calls = 0

    async def identify(self, wav: bytes, /) -> IdentifyOutcome:
        self.calls += 1
        return await super().identify(wav)


class _BreakableCollection(FakeCollection):
    def __init__(self) -> None:
        super().__init__(None)
        self.broken = False

    def breaks(self) -> None:
        self.broken = True
        self._generation += 1

    def find(
        self,
        query: Query,
        threshold: float,
        *,
        preferred_track_ref: TrackRef | None = None,
    ) -> tuple[Reading, ...]:
        if self.broken:
            raise RuntimeError("boom")
        return ()


async def test_a_seed_that_settles_the_readings_tells_the_sinks_the_record() -> None:
    under_test = await unseeded_album_session(IDENTIFICATION)
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
        Reading(release=_TWIN, track=_TWIN.tracks[0], title_similarity=0.9),
    )
    await identify_once(under_test, 12.0)
    under_test.collection.readings = (
        Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
    )

    await identify_once(under_test, 100.0)

    unsettled, settled = _identified(under_test)
    assert not unsettled.now_playing.settled
    assert settled.now_playing.settled
    assert settled.corrects
    assert settled.now_playing.track.position == "A1"


async def identify_once(under_test: AlbumSessionUnderTest, now: float = 0.0) -> bool:
    """Run one identification end to end. True where it was accepted."""
    generation = under_test.session_generation.value
    under_test.identify_scheduler.schedule(now, ScheduleReason.NEEDLE_DOWN, delay=0.0)
    await poll_identify(under_test, now)
    return under_test.session_generation.value != generation


async def poll_identify(under_test: AlbumSessionUnderTest, now: float) -> None:
    await under_test.album_session.step(now)
    await settle(under_test)
    await under_test.album_session.step(now)


async def settle(under_test: AlbumSessionUnderTest) -> None:
    await under_test.identify_scheduler.wait_for_answer()


async def unseeded_album_session(
    identification: Identification | None,
    found_track: Track = RELEASE.tracks[0],
    duration_cache: DurationCache | None = None,
) -> AlbumSessionUnderTest:
    under_test = fakes.album_session(
        reading=Reading(release=RELEASE, track=found_track, title_similarity=0.9),
        identification=identification,
        duration_cache=duration_cache,
    )
    await _already_playing(under_test)
    return under_test


async def test_giving_up_on_the_readings_tells_the_sinks_the_likeliest() -> None:
    under_test = fakes.album_session()
    under_test.playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
            (Reading(release=_TWIN, track=_TWIN.tracks[0], title_similarity=0.9),),
        ),
        IDENTIFICATION,
        now=0.0,
    )
    await _already_playing(under_test)
    for boundary in (10.0, 20.0, 30.0):
        await gap_at(under_test, now=boundary)
        await resume_at(under_test, now=boundary + 2.0)
    under_test.sink.received.clear()

    await gap_at(under_test, now=40.0)  # the fourth boundary settles the readings
    await resume_at(under_test, now=42.0)

    (settled,) = _identified(under_test)
    assert settled.now_playing.settled
    assert settled.corrects
    assert settled.now_playing.track.position == "A1"


async def test_readings_settled_at_a_real_gap_correct_the_track_that_ended() -> None:
    under_test = fakes.album_session()
    under_test.playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9),
            (Reading(release=_TWIN, track=_TWIN.tracks[0], title_similarity=0.9),),
        ),
        IDENTIFICATION,
        now=0.0,
    )
    await _already_playing(under_test)
    for boundary in (10.0, 20.0, 30.0):
        await gap_at(under_test, now=boundary)
        await resume_at(under_test, now=boundary + 2.0)
    under_test.sink.received.clear()

    await gap_at(under_test, now=195.0)  # the fourth boundary, at the track's end
    await resume_at(under_test, now=197.0)

    corrected, advanced = _identified(under_test)
    assert corrected.corrects
    assert corrected.now_playing.settled
    assert corrected.now_playing.track.position == "A1"
    assert not advanced.corrects
    assert advanced.now_playing.track.position == "A2"
    events = [type(e).__name__ for e in under_test.sink.received]
    assert events.index("TrackIdentified") < events.index("TrackEnded")


async def _already_playing(
    under_test: AlbumSessionUnderTest, *, music_since: float | None = None
) -> None:
    await transition_at(
        under_test, TurntableState.IDLE, TurntableState.NEEDLE_DOWN, now=0.0
    )
    await transition_at(
        under_test,
        TurntableState.NEEDLE_DOWN,
        TurntableState.PLAYING,
        now=0.0,
        music_since=music_since,
    )
    under_test.sink.sent.clear()
    under_test.sink.received.clear()
    under_test.identify_scheduler.abandon(ScheduleReason.PLAYBACK_ENDED)


async def gap_at(under_test: AlbumSessionUnderTest, now: float) -> None:
    await transition_at(
        under_test, TurntableState.PLAYING, TurntableState.SILENCE, now=now
    )


async def resume_at(
    under_test: AlbumSessionUnderTest, now: float, *, music_since: float | None = None
) -> None:
    await transition_at(
        under_test,
        TurntableState.SILENCE,
        TurntableState.PLAYING,
        now=now,
        music_since=music_since,
    )


async def transition_at(
    under_test: AlbumSessionUnderTest,
    before: TurntableState,
    after: TurntableState,
    *,
    now: float,
    music_since: float | None = None,
) -> None:
    """A transition into playing given no ``music_since`` takes ``now``."""
    under_test.turntable.emit(
        IntoPlaying(before, music_since=now if music_since is None else music_since)
        if after is TurntableState.PLAYING
        else TurntableTransition(before, after)
    )
    await under_test.album_session.step(now)


def _identified(under_test: AlbumSessionUnderTest) -> list[TrackIdentified]:
    return [e for e in under_test.sink.received if isinstance(e, TrackIdentified)]


_TWIN = Release(
    discogs_id=2,
    title="Twin",
    artist="Artist",
    tracks=RELEASE.tracks,
)
