"""The local playhead's side/track-position signals for the state machine."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import journal
from now_spinning.analyze.playhead import (
    NowPlaying,
    QuietWindow,
    ReleasePlayhead,
)
from now_spinning.collection.collection import Match
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification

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
    title="Two",
    artist="Artist",
    album="Album",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)


def playing(playhead: ReleasePlayhead) -> NowPlaying:
    """Where the playhead's playhead is."""
    now_playing = playhead.now_playing
    assert now_playing is not None
    return now_playing


def seeded_playhead(
    track_index: int, duration_ms: int | None = 200_000
) -> ReleasePlayhead:
    playhead = ReleasePlayhead()
    release = RELEASE
    if duration_ms != 200_000:
        tracks = tuple(
            Track(
                position=t.position,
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
    playhead.seed(
        (Match(release=release, track=track, similarity=0.9),), ident, now=0.0
    )
    return playhead


def test_not_at_end_of_side_on_an_earlier_track() -> None:
    playhead = seeded_playhead(track_index=1)

    assert not playhead.at_end_of_side(now=190.0)


def test_quiet_passage_early_in_the_last_track_is_not_end_of_side() -> None:
    # A quiet stretch mid-song on the side's closer must not arm run-out
    # detection: the playhead is nowhere near the track's end.
    playhead = seeded_playhead(track_index=2)

    assert not playhead.at_end_of_side(now=60.0)


def test_at_end_of_side_once_the_last_track_nears_its_end() -> None:
    playhead = seeded_playhead(track_index=2)

    assert playhead.at_end_of_side(now=170.0)  # 85% of 200s


def test_last_track_without_a_duration_counts_whole() -> None:
    playhead = seeded_playhead(track_index=2, duration_ms=None)

    assert playhead.at_end_of_side(now=10.0)


TWO_SIDED = Release(
    discogs_id=2,
    title="Two Sider",
    artist="Artist",
    tracks=(
        Track(position="A1", index=1, title="One", duration_ms=200_000),
        Track(position="A2", index=2, title="Two", duration_ms=200_000),
        Track(position="B1", index=3, title="Three", duration_ms=200_000),
    ),
)


def playhead_on(release: Release, track_index: int) -> ReleasePlayhead:
    playhead = ReleasePlayhead()
    track = release.tracks[track_index - 1]
    playhead.seed(
        (Match(release=release, track=track, similarity=0.9),), IDENT, now=0.0
    )
    return playhead


def test_the_end_of_a_first_side_is_not_the_end_of_the_record() -> None:
    """The side is over and the record is not, which is the flip."""
    playhead = playhead_on(TWO_SIDED, track_index=2)

    assert playhead.at_end_of_side(now=170.0)
    assert not playhead.at_end_of_record(now=170.0)


def test_the_end_of_the_last_side_is_the_end_of_the_record() -> None:
    playhead = playhead_on(TWO_SIDED, track_index=3)

    assert playhead.at_end_of_record(now=170.0)


def test_a_record_with_one_side_ends_when_that_side_does() -> None:
    playhead = playhead_on(RELEASE, track_index=2)

    assert playhead.at_end_of_record(now=170.0)


def test_mid_side_is_the_end_of_neither() -> None:
    playhead = playhead_on(TWO_SIDED, track_index=3)

    assert not playhead.at_end_of_record(now=60.0)


def test_seed_adopts_identified_duration_when_discogs_has_none() -> None:
    playhead = seeded_playhead(track_index=2, duration_ms=None)
    ident = Identification(
        title="Two",
        artist="Artist",
        album="Album",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        confidence=90,
    )
    release = playing(playhead).release
    playhead.seed(
        (Match(release=release, track=release.tracks[1], similarity=0.9),),
        ident,
        now=0.0,
    )

    assert playing(playhead).track.duration_ms == 180_000
    # The release's own tracklist stays as Discogs published it.
    assert release.tracks[1].duration_ms is None


def test_seed_keeps_discogs_duration_over_the_identified_one() -> None:
    playhead = seeded_playhead(track_index=2)  # Discogs says 200s

    assert playing(playhead).track.duration_ms == 200_000


def test_local_advance_clears_stale_identification_fields() -> None:
    playhead = seeded_playhead(track_index=1)

    from now_spinning.analyze.playhead import ResumeVerdict

    assert playhead.advance_on_resume(now=199.0) is ResumeVerdict.ADVANCED
    assert playing(playhead).track.position == "A2"
    assert playing(playhead).fingerprint_id is None
    assert playing(playhead).match_similarity is None


def test_resume_past_a_seeded_duration_verifies_instead_of_advancing() -> None:
    from now_spinning.analyze.playhead import ResumeVerdict

    # Discogs has no duration; the seed adopts the identified 180s, which may have
    # matched a different edit, so a boundary-looking resume must not
    # advance locally on that number.
    playhead = seeded_playhead(track_index=1, duration_ms=None)
    ident = Identification(
        title="One",
        artist="Artist",
        album="Album",
        fingerprint_id="x",
        duration_ms=180_000,
        play_offset_ms=0,
        confidence=90,
    )
    release = playing(playhead).release
    playhead.seed(
        (Match(release=release, track=release.tracks[0], similarity=0.9),),
        ident,
        now=0.0,
    )

    assert playhead.advance_on_resume(now=175.0) is ResumeVerdict.VERIFY_BOUNDARY
    assert playing(playhead).track.position == "A1"


def test_snapshot_offset_is_derived_from_the_anchor() -> None:
    playhead = seeded_playhead(track_index=1)

    def offset_at(now: float) -> int:
        snapshot = playhead.current_snapshot(now=now)
        assert snapshot is not None
        return snapshot.play_offset_ms

    # 30s after the seed the derived offset must follow, no stored copy.
    assert offset_at(30.0) == 30_000
    assert offset_at(45.0) == 45_000
    # Past the track's end too: the offset is a position, and the history
    # derives the start from it.
    assert offset_at(999.0) == 999_000


def test_the_seed_is_journaled_on_the_time_base(tmp_path: Path) -> None:
    """``started_at`` is a monotonic moment. The entry beside the identify
    request's ``clip_start_t`` must be comparable with it, so it is written
    as seconds since the process began."""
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
    playhead = ReleasePlayhead()

    playhead.seed(
        (Match(release=RELEASE, track=RELEASE.tracks[1], similarity=0.9),),
        replace(IDENT, play_offset_ms=27_000),
        now=150.0,
    )

    journal.close()
    (seeded,) = [
        json.loads(line)
        for line in path.read_text().splitlines()
        if json.loads(line)["kind"] == "playhead.seeded"
    ]
    assert seeded["started_t"] == 23.0


def test_a_quiet_window_measures_a_start_that_fell_inside_it() -> None:
    quiet = QuietWindow(since=27.0, until=37.0)

    assert quiet.before_music(30.0) == 7.0
    # Already playing when the quiet began: the quiet was a passage within it.
    assert quiet.before_music(23.0) is None
    # On the music itself.
    assert quiet.before_music(37.0) is None
