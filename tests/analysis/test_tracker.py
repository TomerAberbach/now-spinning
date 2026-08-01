"""The local playhead's side/track-position signals for the state machine."""

from record_keeper.analysis.tracker import NowPlaying, Tracker
from record_keeper.catalog.collection import Match
from record_keeper.catalog.release import Release, Track
from record_keeper.identify.identification import Identification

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
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    score=90,
)


def playing(tracker: Tracker) -> NowPlaying:
    """Where the tracker's playhead is."""
    now_playing = tracker.now_playing
    assert now_playing is not None
    return now_playing


def seeded_tracker(track_index: int, duration_ms: int | None = 200_000) -> Tracker:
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
    # stays duration-less (the seed adopts the identified duration when Discogs
    # has none).
    from dataclasses import replace

    ident = replace(IDENT, duration_ms=duration_ms)
    tracker.seed(Match(release=release, track=track, score=0.9), ident, now=0.0)
    return tracker


def test_not_at_end_of_side_on_an_earlier_track() -> None:
    tracker = seeded_tracker(track_index=1)

    assert not tracker.at_end_of_side(now=190.0)


def test_quiet_passage_early_in_the_last_track_is_not_end_of_side() -> None:
    # A quiet stretch mid-song on the side's closer must not arm run-out
    # detection: the playhead is nowhere near the track's end.
    tracker = seeded_tracker(track_index=2)

    assert not tracker.at_end_of_side(now=60.0)


def test_at_end_of_side_once_the_last_track_nears_its_end() -> None:
    tracker = seeded_tracker(track_index=2)

    assert tracker.at_end_of_side(now=170.0)  # 85% of 200s


def test_last_track_without_a_duration_counts_whole() -> None:
    tracker = seeded_tracker(track_index=2, duration_ms=None)

    assert tracker.at_end_of_side(now=10.0)


def test_seed_adopts_identified_duration_when_discogs_has_none() -> None:
    tracker = seeded_tracker(track_index=2, duration_ms=None)
    ident = Identification(
        title="Two",
        artist="Artist",
        album="Album",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        score=90,
    )
    release = playing(tracker).release
    tracker.seed(
        Match(release=release, track=release.tracks[1], score=0.9), ident, now=0.0
    )

    assert playing(tracker).track.duration_ms == 180_000
    # The release's own tracklist stays as Discogs published it.
    assert release.tracks[1].duration_ms is None


def test_seed_keeps_discogs_duration_over_the_identified_one() -> None:
    tracker = seeded_tracker(track_index=2)  # Discogs says 200s

    assert playing(tracker).track.duration_ms == 200_000


def test_local_advance_clears_stale_identification_fields() -> None:
    tracker = seeded_tracker(track_index=1)

    from record_keeper.analysis.tracker import Resume

    assert tracker.advance_on_resume(now=199.0) is Resume.ADVANCED
    assert playing(tracker).track.position == "A2"
    assert playing(tracker).fingerprint_id is None
    assert playing(tracker).match_score is None


def test_resume_past_a_seeded_duration_verifies_instead_of_advancing() -> None:
    from record_keeper.analysis.tracker import Resume

    # Discogs has no duration; the seed adopts the identified 180s, which may have
    # matched a different edit, so a boundary-looking resume must not
    # advance locally on that number.
    tracker = seeded_tracker(track_index=1, duration_ms=None)
    ident = Identification(
        title="One",
        artist="Artist",
        album="Album",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        score=90,
    )
    release = playing(tracker).release
    tracker.seed(
        Match(release=release, track=release.tracks[0], score=0.9), ident, now=0.0
    )

    assert tracker.advance_on_resume(now=175.0) is Resume.VERIFY_BOUNDARY
    assert playing(tracker).track.position == "A1"


def test_snapshot_offset_is_derived_from_the_anchor() -> None:
    tracker = seeded_tracker(track_index=1)

    def offset_at(now: float) -> int:
        snapshot = tracker.current_snapshot(now=now)
        assert snapshot is not None
        return snapshot.play_offset_ms

    # 30s after the seed the derived offset must follow, no stored copy.
    assert offset_at(30.0) == 30_000
    assert offset_at(45.0) == 45_000
    # Clamped to the track's duration once playback has halted.
    assert offset_at(999.0) == 200_000
