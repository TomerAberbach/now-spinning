"""The local playhead's side/track-position signals for the state machine."""

from record_keeper.catalog.discogs import Match
from record_keeper.events.tracker import Tracker
from record_keeper.models import Identification, Release, Track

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
    title="Two",
    artist="Artist",
    album="Album",
    acrid="x",
    duration_ms=200_000,
    play_offset_ms=0,
    score=90,
)


def seeded_tracker(track_index, duration_ms=200_000):
    tracker = Tracker()
    release = RELEASE
    if duration_ms != 200_000:
        tracks = tuple(
            Track(
                position=t.position,
                side=t.side,
                index=t.index,
                title=t.title,
                duration_ms=duration_ms,
            )
            for t in RELEASE.tracks
        )
        release = Release(discogs_id=1, title="Album", artist="Artist", tracks=tracks)
    track = release.tracks[track_index - 1]
    # The ident's duration mirrors the track's, so a duration-less track
    # stays duration-less (seed adopts ACR's duration when Discogs has none).
    from dataclasses import replace

    ident = replace(IDENT, duration_ms=duration_ms)
    tracker.seed(Match(release=release, track=track, score=0.9), ident, now=0.0)
    return tracker


def test_not_at_end_of_side_on_an_earlier_track():
    tracker = seeded_tracker(track_index=1)

    assert not tracker.at_end_of_side(now=190.0)


def test_quiet_passage_early_in_the_last_track_is_not_end_of_side():
    # A quiet stretch mid-song on the side's closer must not arm run-out
    # detection: the playhead is nowhere near the track's end.
    tracker = seeded_tracker(track_index=2)

    assert not tracker.at_end_of_side(now=60.0)


def test_at_end_of_side_once_the_last_track_nears_its_end():
    tracker = seeded_tracker(track_index=2)

    assert tracker.at_end_of_side(now=170.0)  # 85% of 200s


def test_last_track_without_a_duration_counts_whole():
    tracker = seeded_tracker(track_index=2, duration_ms=None)

    assert tracker.at_end_of_side(now=10.0)


def test_seed_adopts_acr_duration_when_discogs_has_none():
    tracker = seeded_tracker(track_index=2, duration_ms=None)
    ident = Identification(
        title="Two",
        artist="Artist",
        album="Album",
        acrid="x",
        duration_ms=180_000,
        play_offset_ms=0,
        score=90,
    )
    release = tracker.now_playing.release
    tracker.seed(
        Match(release=release, track=release.tracks[1], score=0.9), ident, now=0.0
    )

    assert tracker.now_playing.track.duration_ms == 180_000
    # The release's own tracklist stays as Discogs published it.
    assert release.tracks[1].duration_ms is None


def test_seed_keeps_discogs_duration_over_acr():
    tracker = seeded_tracker(track_index=2)  # Discogs says 200s

    assert tracker.now_playing.track.duration_ms == 200_000


def test_local_advance_clears_stale_identification_fields():
    tracker = seeded_tracker(track_index=1)

    from record_keeper.events.tracker import Resume

    assert tracker.advance_on_resume(now=199.0) is Resume.ADVANCED
    assert tracker.now_playing.track.position == "A2"
    assert tracker.now_playing.acrid is None
    assert tracker.now_playing.match_score is None


def test_resume_past_a_seeded_duration_verifies_instead_of_advancing():
    from record_keeper.events.tracker import Resume

    # Discogs has no duration; the seed adopts ACR's 180s. ACR may have
    # matched a different edit, so a boundary-looking resume must not
    # advance locally on that number.
    tracker = seeded_tracker(track_index=1, duration_ms=None)
    ident = Identification(
        title="One",
        artist="Artist",
        album="Album",
        acrid="x",
        duration_ms=180_000,
        play_offset_ms=0,
        score=90,
    )
    release = tracker.now_playing.release
    tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), ident, now=0.0
    )

    assert tracker.advance_on_resume(now=175.0) is Resume.VERIFY_BOUNDARY
    assert tracker.now_playing.track.position == "A1"


def test_snapshot_offset_is_derived_from_the_anchor():
    tracker = seeded_tracker(track_index=1)

    # 30s after the seed the derived offset must follow, no stored copy.
    assert tracker.current_snapshot(now=30.0)["play_offset_ms"] == 30_000
    assert tracker.current_snapshot(now=45.0)["play_offset_ms"] == 45_000
    # Clamped to the track's duration once playback has halted.
    assert tracker.current_snapshot(now=999.0)["play_offset_ms"] == 200_000
