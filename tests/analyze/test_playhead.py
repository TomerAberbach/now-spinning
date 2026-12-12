from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from now_spinning import journal
from now_spinning.analyze.playhead import (
    GapVerdict,
    NowPlaying,
    Playhead,
    PlayheadAsk,
    ResumeVerdict,
    SilenceWindow,
)
from now_spinning.analyze.turntable import TrackEndDensity
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification
from now_spinning.journal.reader import of_kind


def test_not_at_end_of_side_on_an_earlier_track() -> None:
    playhead = seeded_playhead(track_index=1)

    assert not playhead.at_end_of_side(now=190.0)


def test_quiet_passage_early_in_the_last_track_is_not_end_of_side() -> None:
    playhead = seeded_playhead(track_index=2)

    assert not playhead.at_end_of_side(now=60.0)


def test_at_end_of_side_once_the_last_track_nears_its_end() -> None:
    playhead = seeded_playhead(track_index=2)

    assert playhead.at_end_of_side(now=170.0)  # 85% in, past the 0.8 near-end fraction


def test_last_track_without_a_duration_counts_whole() -> None:
    playhead = seeded_playhead(track_index=2, duration_ms=None)

    assert playhead.at_end_of_side(now=10.0)


def test_a_first_side_of_two_is_not_the_last() -> None:
    playhead = playhead_on(TWO_SIDED, track_index=2)

    assert not playhead.on_last_side()


def test_the_second_of_two_sides_is_the_last() -> None:
    playhead = playhead_on(TWO_SIDED, track_index=3)

    assert playhead.on_last_side()


def test_the_only_side_is_the_last() -> None:
    playhead = playhead_on(RELEASE, track_index=2)

    assert playhead.on_last_side()


def test_without_side_letters_only_the_last_track_is_on_the_last_side() -> None:
    unlettered = replace(
        RELEASE,
        tracks=(
            Track(position="1", title="One", duration_ms=200_000),
            Track(position="2", title="Two", duration_ms=200_000),
        ),
    )

    assert not playhead_on(unlettered, track_index=1).on_last_side()
    assert playhead_on(unlettered, track_index=2).on_last_side()


def test_a_box_set_ends_on_the_side_its_tracklist_ends_on() -> None:
    box_set = Release(
        discogs_id=3,
        title="Box",
        artist="Artist",
        tracks=(
            Track(position="Z1", title="One", duration_ms=200_000),
            Track(position="AA1", title="Two", duration_ms=200_000),
        ),
    )

    assert not playhead_on(box_set, track_index=1).on_last_side()
    assert playhead_on(box_set, track_index=2).on_last_side()


def test_seed_adopts_identified_duration_when_discogs_has_none() -> None:
    playhead = seeded_playhead(track_index=2, duration_ms=None)
    identification = Identification(
        title="Two",
        artist="Artist",
        release_title="Title",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        confidence=90,
    )
    release = now_playing_of(playhead).release
    playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[1], title_similarity=0.9)
        ),
        identification,
        now=0.0,
    )

    assert now_playing_of(playhead).duration_ms == 180_000
    assert now_playing_of(playhead).track.duration_ms is None


def test_seed_keeps_discogs_duration_over_the_identified_one() -> None:
    playhead = seeded_playhead(track_index=2)

    assert now_playing_of(playhead).duration_ms == 200_000
    assert now_playing_of(playhead).seeded_duration_ms is None


def test_an_offset_past_the_last_tracks_published_duration_adopts_the_identified() -> (
    None
):
    playhead = playhead_on(RELEASE, track_index=2)

    seeded = playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=300_000, play_offset_ms=210_000),
        now=210.0,
    )

    assert now_playing_of(playhead).duration_ms == 300_000
    assert seeded.duration_untold
    assert not playhead.at_end_of_side(now=215.0)
    assert playhead.at_end_of_side(now=290.0)


@pytest.mark.parametrize(
    ("play_offset_ms", "identified_ms", "medley_part"),
    [
        pytest.param(190_000, 300_000, None, id="offset within the published one"),
        pytest.param(None, 300_000, None, id="no offset"),
        pytest.param(210_000, None, None, id="no identified duration"),
        pytest.param(200_000, 300_000, None, id="offset at the published one"),
        pytest.param(300_000, 300_000, None, id="offset at the identified one"),
        pytest.param(203_000, 209_000, None, id="durations within 5%"),
        pytest.param(210_000, 300_000, 0, id="medley"),
    ],
)
def test_the_published_duration_stands_where_the_offset_does_not_disprove_it(
    play_offset_ms: int | None, identified_ms: int | None, medley_part: int | None
) -> None:
    playhead = playhead_on(RELEASE, track_index=2)

    playhead.seed(
        Readings(
            Reading(
                release=RELEASE,
                track=RELEASE.tracks[1],
                title_similarity=0.9,
                medley_part=medley_part,
            )
        ),
        replace(
            IDENTIFICATION, duration_ms=identified_ms, play_offset_ms=play_offset_ms
        ),
        now=350.0,
    )

    assert now_playing_of(playhead).duration_ms == 200_000


def test_an_offset_the_playhead_did_not_reach_leaves_the_published_duration() -> None:
    playhead = playhead_on(RELEASE, track_index=2)

    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=400_000, play_offset_ms=215_000),
        now=185.0,
    )

    assert now_playing_of(playhead).duration_ms == 200_000


def test_a_duration_that_displaced_the_published_one_outlasts_a_reseed() -> None:
    playhead = playhead_on(RELEASE, track_index=2)
    readings = Readings(
        Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9)
    )
    playhead.seed(
        readings,
        replace(IDENTIFICATION, duration_ms=300_000, play_offset_ms=210_000),
        now=210.0,
    )

    seeded = playhead.seed(
        readings, replace(IDENTIFICATION, play_offset_ms=None), now=230.0
    )

    assert now_playing_of(playhead).duration_ms == 300_000
    assert not seeded.duration_untold


def test_an_earlier_track_advances_past_its_disproved_published_duration() -> None:
    playhead = playhead_on(RELEASE, track_index=1)
    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=300_000, play_offset_ms=210_000),
        now=210.0,
    )

    verdict = resumed(playhead, now=220.0)

    assert verdict == ResumeVerdict(GapVerdict.REAL, advanced=True)


def test_local_advance_clears_stale_identification_fields() -> None:
    playhead = seeded_playhead(track_index=1)

    assert resumed(playhead, now=199.0).advanced
    assert now_playing_of(playhead).track.position == "A2"
    assert now_playing_of(playhead).fingerprint_id is None
    assert now_playing_of(playhead).title_similarity is None


def test_resume_past_a_learned_duration_verifies_instead_of_advancing() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    release = now_playing_of(playhead).release
    learned = replace(release.tracks[0], duration_ms=180_000, duration_learned=True)
    release = replace(release, tracks=(learned, *release.tracks[1:]))
    playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=None),
        now=0.0,
    )

    assert resumed(playhead, now=175.0) == ResumeVerdict(
        GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE
    )
    assert now_playing_of(playhead).track.position == "A1"
    assert now_playing_of(playhead).duration_ms == 180_000
    assert now_playing_of(playhead).track.duration_learned


def test_the_identifiers_length_displaces_a_learned_one() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    release = now_playing_of(playhead).release
    learned = replace(release.tracks[0], duration_ms=259_000, duration_learned=True)
    release = replace(release, tracks=(learned, *release.tracks[1:]))
    playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, duration_ms=181_000),
        now=0.0,
    )

    assert now_playing_of(playhead).duration_ms == 181_000
    assert now_playing_of(playhead).seeded_duration_ms == 181_000


def test_the_identifiers_length_displacing_a_lent_one_is_reported() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    release = now_playing_of(playhead).release
    learned = replace(release.tracks[0], duration_ms=259_000, duration_learned=True)
    release = replace(release, tracks=(learned, *release.tracks[1:]))
    readings = Readings(
        Reading(release=release, track=release.tracks[0], title_similarity=0.9)
    )
    playhead.seed(readings, replace(IDENTIFICATION, duration_ms=None), now=0.0)

    seeded = playhead.seed(
        readings, replace(IDENTIFICATION, duration_ms=181_000), now=0.0
    )

    assert seeded.duration_untold
    assert not playhead.seed(
        readings, replace(IDENTIFICATION, duration_ms=181_000), now=0.0
    ).duration_untold


def test_resume_past_a_seeded_duration_verifies_instead_of_advancing() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    identification = Identification(
        title="One",
        artist="Artist",
        release_title="Title",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        confidence=90,
    )
    release = now_playing_of(playhead).release
    playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        identification,
        now=0.0,
    )

    assert resumed(playhead, now=175.0) == ResumeVerdict(
        GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE
    )
    assert now_playing_of(playhead).track.position == "A1"


def test_snapshot_offset_is_derived_from_the_anchor() -> None:
    playhead = seeded_playhead(track_index=1)

    def offset_at(now: float) -> int:
        snapshot = playhead.current_snapshot(now=now)
        assert snapshot is not None
        return snapshot.play_offset_ms

    assert offset_at(30.0) == 30_000
    assert offset_at(45.0) == 45_000
    assert offset_at(999.0) == 999_000


def test_the_seed_is_journaled_on_the_time_base(tmp_path: Path) -> None:
    journal.start(
        tmp_path,
        datetime(2026, 1, 1, tzinfo=UTC),
        keep=2,
        version="test",
        config={},
        clock=lambda: 100.0,
    )
    path = journal.path()
    assert path is not None
    playhead = Playhead()

    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[1], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, play_offset_ms=27_000),
        now=150.0,
    )

    journal.close()
    (seeded,) = of_kind(path, "playhead.seeded")
    assert seeded["started_t"] == 23.0


def test_a_silence_window_measures_a_start_that_fell_inside_it() -> None:
    silence_window = SilenceWindow(since=27.0, until=37.0)

    assert silence_window.before_music(30.0) == 7.0
    assert silence_window.before_music(23.0) is None
    assert silence_window.before_music(37.0) is None


def test_one_reading_is_settled() -> None:
    playhead = Playhead()
    playhead.seed(Readings(_at(EP, "A2")), _identification("Don't You"), now=0.0)

    assert playhead.settled
    assert playhead.track_ref() == EP.track_ref(EP.tracks[1])


def test_two_readings_are_unsettled_and_answer_as_the_likeliest() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    assert not playhead.settled
    assert playhead.track_ref() == EP.track_ref(EP.tracks[1])
    snapshot = playhead.current_snapshot(now=0.0)
    assert snapshot is not None
    assert snapshot.release.discogs_id == EP.discogs_id


def test_the_side_is_the_last_only_where_every_reading_says_so() -> None:
    playhead = Playhead()
    playhead.seed(
        Readings(_at(EP, "A3"), (_at(DELUXE, "B4"),)),
        _identification("Treadmill"),
        now=0.0,
    )

    assert not playhead.on_last_side()


def test_the_side_is_the_last_where_both_readings_say_so() -> None:
    playhead = Playhead()
    playhead.seed(
        Readings(_at(EP, "A3"), (_at(ALBUM, "B4"),)),
        _identification("Treadmill"),
        now=0.0,
    )

    assert playhead.on_last_side()


def test_an_unsettled_resume_asks_for_an_identification() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    assert resumed(playhead, now=220.0) == ResumeVerdict(
        GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY
    )


def test_a_track_only_one_reading_has_settles_it() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    playhead.seed(
        Readings(_at(EP, "A3")), _identification("The Faster the Treadmill"), now=220.0
    )

    assert playhead.settled
    assert playhead.track_ref() == EP.track_ref(EP.tracks[2])


def test_a_reading_that_cannot_reach_the_next_track_is_dropped() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    playhead.seed(
        Readings(_at(ALBUM, "B4"), (_at(EP, "A1"),)),
        _identification("Working"),
        now=220.0,
    )

    assert playhead.settled
    assert playhead.track_ref() == ALBUM.track_ref(ALBUM.tracks[1])


def test_an_identification_no_reading_explains_starts_again() -> None:
    playhead = Playhead()
    playhead.seed(Readings(_at(EP, "A2")), _identification("Don't You"), now=0.0)

    playhead.seed(Readings(_at(ALBUM, "B4")), _identification("Working"), now=220.0)

    assert playhead.settled
    assert playhead.track_ref() == ALBUM.track_ref(ALBUM.tracks[1])


def test_the_side_ends_only_where_every_reading_agrees() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    assert not playhead.at_end_of_side(now=300.0)


def test_readings_nothing_tells_apart_are_given_up_on() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)

    verdicts = [_boundary(playhead, now=t) for t in (220.0, 440.0, 660.0)]

    assert verdicts == [ResumeVerdict(GapVerdict.REAL, ask=PlayheadAsk.REIDENTIFY)] * 3
    assert not playhead.settled
    assert playhead.settle_readings()
    resumed(playhead, now=880.0)
    assert playhead.settled
    assert playhead.track_ref() is not None


def test_a_local_advance_stops_at_the_last_track_of_the_side() -> None:
    playhead = playhead_on(TWO_SIDED, track_index=2)

    verdict = resumed(playhead, now=199.0)

    assert not verdict.advanced
    assert now_playing_of(playhead).track.position == "A2"
    assert playhead.at_end_of_side(now=199.0)


def test_a_track_with_no_side_continues_the_side_before_it() -> None:
    release = replace(
        TWO_SIDED,
        tracks=(
            Track(position="A1", title="One", duration_ms=200_000),
            Track(position="2", title="Two", duration_ms=200_000),
        ),
    )
    playhead = playhead_on(release, track_index=1)

    at_end_of_side = playhead.at_end_of_side(now=199.0)
    verdict = resumed(playhead, now=199.0)

    assert not at_end_of_side
    assert verdict.advanced
    assert now_playing_of(playhead).track.position == "2"


def playhead_on(release: Release, track_index: int) -> Playhead:
    playhead = Playhead()
    track = release.tracks[track_index - 1]
    playhead.seed(
        Readings(Reading(release=release, track=track, title_similarity=0.9)),
        IDENTIFICATION,
        now=0.0,
    )
    return playhead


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
    title="Two",
    artist="Artist",
    release_title="Title",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)

TWO_SIDED = Release(
    discogs_id=2,
    title="Two Sider",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
        Track(position="B1", title="Three", duration_ms=200_000),
    ),
)


def test_a_local_advance_anchors_where_the_music_came_back() -> None:
    playhead = seeded_playhead(track_index=1)

    assert resumed(playhead, now=199.0, music_since=197.5).advanced

    assert now_playing_of(playhead).started_at == 197.5


def _both() -> Readings:
    return Readings(_at(EP, "A2"), (_at(ALBUM, "B3"),))


def _at(release: Release, position: str) -> Reading:
    track = next(track for track in release.tracks if track.position == position)
    return Reading(release=release, track=track, title_similarity=1.0)


EP = Release(
    discogs_id=17542006,
    title="Cool Is Just A Number",
    artist="I Fight Dragons",
    tracks=(
        Track("A1", "Power Up (Intro)", 60_000),
        Track("A2", "Don't You?", 219_000),
        Track("A3", "The Faster The Treadmill...", 223_000),
    ),
)
ALBUM = Release(
    discogs_id=25144504,
    title="KABOOM!",
    artist="I Fight Dragons",
    tracks=(
        Track("B3", "Don't You?", 225_000),
        Track("B4", "Working", 180_000),
    ),
)

DELUXE = Release(
    discogs_id=25144505,
    title="KABOOM! (Deluxe)",
    artist="I Fight Dragons",
    tracks=(
        Track("B3", "Don't You?", 225_000),
        Track("B4", "The Faster The Treadmill...", 223_000),
        Track("C1", "Working", 180_000),
    ),
)


@pytest.mark.parametrize(
    "readings,expected",
    [(Readings(_at(EP, "A2")), True), (_both(), False)],
    ids=["one-reading", "two-readings"],
)
def test_a_snapshot_says_whether_the_reading_is_settled(
    readings: Readings, expected: bool
) -> None:
    playhead = Playhead()
    playhead.seed(readings, _identification("Don't You"), now=0.0)

    snapshot = playhead.current_snapshot(now=10.0)

    assert snapshot is not None
    assert snapshot.settled is expected


def test_reseeds_that_narrow_nothing_still_count_toward_giving_up() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _identification("Don't You"), now=0.0)
    for boundary in (220.0, 440.0, 660.0):
        _boundary(playhead, now=boundary)
        playhead.seed(_both(), _identification("Don't You"), now=boundary + 12.0)

    _boundary(playhead, now=880.0)

    assert playhead.settled


def test_a_reseed_that_narrows_the_readings_starts_the_count_over() -> None:
    playhead = Playhead()
    playhead.seed(
        Readings(_at(EP, "A2"), (_at(ALBUM, "B3"), _at(DELUXE, "B3"))),
        _identification("Don't You"),
        now=0.0,
    )
    for boundary in (220.0, 440.0, 660.0):
        _boundary(playhead, now=boundary)
    playhead.seed(_both(), _identification("Don't You"), now=672.0)

    _boundary(playhead, now=880.0)

    assert not playhead.settled


def _identification(title: str) -> Identification:
    return Identification(
        title=title,
        artist="I Fight Dragons",
        release_title=None,
        fingerprint_id="x",
        duration_ms=219_000,
        play_offset_ms=0,
        confidence=94,
    )


def _boundary(playhead: Playhead, *, now: float) -> ResumeVerdict:
    """A gap and its resume, as the album session drives them."""
    playhead.settle_readings()
    return resumed(playhead, now=now)


def test_a_verify_stands_against_a_published_duration() -> None:
    playhead = seeded_playhead(track_index=1)
    playhead.mark_verified()

    assert resumed(playhead, now=120.0) == ResumeVerdict(GapVerdict.SPURIOUS)


def test_a_gap_mid_track_against_a_seeded_duration_is_undecided() -> None:
    # The identifier matched a 257 s medley of a track this pressing cuts at
    # 150 s, so the resume at the real boundary comes well short of it.
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    release = now_playing_of(playhead).release
    playhead.seed(
        Readings(
            Reading(release=release, track=release.tracks[0], title_similarity=0.9)
        ),
        replace(IDENTIFICATION, title="One", duration_ms=257_000),
        now=0.0,
    )
    playhead.mark_verified()

    assert resumed(playhead, now=157.0) == ResumeVerdict(
        GapVerdict.UNDECIDED, ask=PlayheadAsk.VERIFY
    )


def test_a_medley_identification_seeds_no_duration() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    release = now_playing_of(playhead).release
    playhead.seed(
        Readings(
            Reading(
                release=release,
                track=release.tracks[0],
                title_similarity=1.0,
                medley_part=0,
            )
        ),
        replace(IDENTIFICATION, title="One / Two", duration_ms=257_000),
        now=0.0,
    )

    assert now_playing_of(playhead).duration_ms is None


def test_a_match_on_a_medley_first_part_is_anchored_at_the_track_start() -> None:
    playhead = _seeded_at_medley_part(0)

    assert now_playing_of(playhead).fingerprint_id == "x"
    assert resumed(playhead, now=120.0) == ResumeVerdict(GapVerdict.SPURIOUS)
    assert resumed(playhead, now=195.0) == ResumeVerdict(GapVerdict.REAL, advanced=True)


def test_a_match_on_a_later_medley_part_anchors_nothing() -> None:
    # The identifier measured its play offset from the medley's start, which
    # is the first part's length before the track's.
    playhead = _seeded_at_medley_part(1)

    assert now_playing_of(playhead).fingerprint_id is None
    assert resumed(playhead, now=120.0) == ResumeVerdict(
        GapVerdict.UNDECIDED, ask=PlayheadAsk.VERIFY
    )
    assert resumed(playhead, now=195.0) == ResumeVerdict(
        GapVerdict.UNDECIDED, ask=PlayheadAsk.ARBITRATE
    )


def _seeded_at_medley_part(part: int) -> Playhead:
    playhead = seeded_playhead(track_index=1)
    release = now_playing_of(playhead).release
    playhead.seed(
        Readings(
            Reading(
                release=release,
                track=release.tracks[0],
                title_similarity=1.0,
                medley_part=part,
            )
        ),
        replace(IDENTIFICATION, title="Zero / One"),
        now=0.0,
    )
    playhead.mark_verified()
    return playhead


def seeded_playhead(track_index: int, duration_ms: int | None = 200_000) -> Playhead:
    playhead = Playhead()
    release = RELEASE
    if duration_ms != 200_000:
        tracks = tuple(
            Track(
                position=track.position,
                title=track.title,
                duration_ms=duration_ms,
            )
            for track in RELEASE.tracks
        )
        release = Release(discogs_id=1, title="Title", artist="Artist", tracks=tracks)
    track = release.tracks[track_index - 1]
    # The seed adopts the identified duration where the track has none, so a
    # duration-less track stays so only if the identification is too.
    identification = replace(IDENTIFICATION, duration_ms=duration_ms)
    playhead.seed(
        Readings(Reading(release=release, track=track, title_similarity=0.9)),
        identification,
        now=0.0,
    )
    return playhead


def now_playing_of(playhead: Playhead) -> NowPlaying:
    now_playing = playhead.now_playing
    assert now_playing is not None
    return now_playing


def resumed(
    playhead: Playhead, *, now: float, music_since: float | None = None
) -> ResumeVerdict:
    return playhead.resume(
        now=now,
        music_since=now if music_since is None else music_since,
        needle_lifted=False,
    )


def test_a_resume_inside_the_track_after_a_lifted_needle_verifies() -> None:
    playhead = seeded_playhead(track_index=1)

    verdict = playhead.resume(now=120.0, music_since=120.0, needle_lifted=True)

    assert verdict == ResumeVerdict(GapVerdict.SPURIOUS, ask=PlayheadAsk.VERIFY)


def test_a_resume_is_journaled_with_the_track_it_left_and_the_one_it_holds(
    journal_file: Path,
) -> None:
    playhead = seeded_playhead(track_index=1)

    resumed(playhead, now=199.0)

    journal.close()
    (resume,) = of_kind(journal_file, "playhead.resume")
    assert resume["advanced"] is True
    assert resume["offset_ms"] == 199_000
    assert resume["duration_ms"] == 200_000
    assert resume["position"] == "A2"


@pytest.mark.parametrize(
    ("identified", "confirmed"),
    [
        pytest.param(["A1"], False, id="once"),
        pytest.param(["A1", "A1"], False, id="the-same-track-twice"),
        pytest.param(["A1", "A2"], True, id="two-tracks"),
        pytest.param(["A1", "A2", "A2"], True, id="then-one-again"),
    ],
)
def test_a_release_is_confirmed_by_identifications_of_two_of_its_tracks(
    identified: list[str], confirmed: bool
) -> None:
    playhead = Playhead()

    for position in identified:
        playhead.seed(Readings(_at(RELEASE, position)), IDENTIFICATION, now=0.0)

    assert now_playing_of(playhead).release_confirmed is confirmed


def test_two_tracks_that_also_fit_another_release_confirm_neither() -> None:
    playhead = Playhead()
    other = replace(RELEASE, discogs_id=99)

    for position in ("A1", "A2"):
        playhead.seed(
            Readings(_at(RELEASE, position), (_at(other, position),)),
            IDENTIFICATION,
            now=0.0,
        )

    assert not now_playing_of(playhead).release_confirmed


@pytest.mark.parametrize(
    ("now", "ask"),
    [(300.0, PlayheadAsk.VERIFY), (404.0, PlayheadAsk.ARBITRATE)],
    ids=["mid-track", "at-its-end"],
)
def test_a_resume_on_an_assumed_track_asks_before_moving_on(
    now: float, ask: PlayheadAsk
) -> None:
    playhead = playhead_on(TWO_SIDED, track_index=1)
    playhead.assume_next_track(music_since=205.0)

    resume_verdict = resumed(playhead, now=now)

    assert resume_verdict == ResumeVerdict(GapVerdict.UNDECIDED, ask=ask)


def test_an_assumed_last_track_without_a_duration_is_not_at_the_end_of_the_side() -> (
    None
):
    playhead = seeded_playhead(track_index=1, duration_ms=None)

    playhead.assume_next_track(music_since=205.0)

    assert not playhead.at_end_of_side(now=210.0)


def test_no_track_is_assumed_to_follow_a_sides_last() -> None:
    playhead = seeded_playhead(track_index=2)

    playhead.assume_next_track(music_since=205.0)

    assert now_playing_of(playhead).track.position == "A2"


def test_identifying_the_track_before_an_assumed_one_confirms_no_release() -> None:
    playhead = seeded_playhead(track_index=1)
    playhead.assume_next_track(music_since=205.0)

    playhead.seed(Readings(_at(RELEASE, "A1")), IDENTIFICATION, now=210.0)

    assert not now_playing_of(playhead).release_confirmed


def test_a_seed_onto_another_release_leaves_it_unconfirmed() -> None:
    playhead = seeded_playhead(track_index=1)

    playhead.seed(Readings(_at(TWO_SIDED, "A1")), IDENTIFICATION, now=200.0)

    assert not now_playing_of(playhead).release_confirmed


def test_an_overrun_clips_from_where_the_track_should_have_ended() -> None:
    playhead = seeded_playhead(track_index=1)

    assert (
        playhead.overrun(now=205.0, max_overrun_s=10.0, track_end_density=None) is None
    )
    assert (
        playhead.overrun(now=211.0, max_overrun_s=10.0, track_end_density=None) == 200.0
    )


def test_a_track_overruns_once(journal_file: Path) -> None:
    playhead = seeded_playhead(track_index=1)

    playhead.overrun(now=211.0, max_overrun_s=10.0, track_end_density=None)

    assert (
        playhead.overrun(now=230.0, max_overrun_s=10.0, track_end_density=None) is None
    )
    journal.close()
    assert len(of_kind(journal_file, "playhead.overrun")) == 1


def test_an_overrun_journals_how_close_the_track_came_to_a_gap(
    journal_file: Path,
) -> None:
    playhead = seeded_playhead(track_index=1)

    playhead.overrun(
        now=211.0,
        max_overrun_s=10.0,
        track_end_density=TrackEndDensity(music=0.15, audible=0.31),
    )

    journal.close()
    (overrun,) = of_kind(journal_file, "playhead.overrun")
    assert (overrun["music_fraction"], overrun["audible_fraction"]) == (0.15, 0.31)


def test_a_track_with_no_duration_never_overruns() -> None:
    playhead = seeded_playhead(track_index=1, duration_ms=None)

    assert (
        playhead.overrun(now=10_000.0, max_overrun_s=10.0, track_end_density=None)
        is None
    )


def test_a_reset_forgets_the_track_and_its_overrun(journal_file: Path) -> None:
    playhead = seeded_playhead(track_index=1)
    playhead.overrun(now=211.0, max_overrun_s=10.0, track_end_density=None)

    playhead.reset()

    assert playhead.now_playing is None
    playhead.seed(
        Readings(
            Reading(release=RELEASE, track=RELEASE.tracks[0], title_similarity=0.9)
        ),
        IDENTIFICATION,
        now=0.0,
    )
    assert (
        playhead.overrun(now=211.0, max_overrun_s=10.0, track_end_density=None) == 200.0
    )
    journal.close()
    assert len(of_kind(journal_file, "playhead.reset")) == 1
