"""The local playhead: its side and track-position signals for the state
machine, and the readings it holds until one is left."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from now_spinning import journal
from now_spinning.analyze.playhead import (
    GapProven,
    NowPlaying,
    Playhead,
    QuietWindow,
    Resume,
)
from now_spinning.collection.collection import Match, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification

RELEASE = Release(
    discogs_id=1,
    title="Album",
    artist="Artist",
    tracks=(
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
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


def playing(playhead: Playhead) -> NowPlaying:
    """Where the playhead's playhead is."""
    now_playing = playhead.now_playing
    assert now_playing is not None
    return now_playing


def seeded_playhead(track_index: int, duration_ms: int | None = 200_000) -> Playhead:
    playhead = Playhead()
    release = RELEASE
    if duration_ms != 200_000:
        tracks = tuple(
            Track(
                position=t.position,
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
        Readings(Match(release=release, track=track, similarity=0.9)), ident, now=0.0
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
        Track(position="A1", title="One", duration_ms=200_000),
        Track(position="A2", title="Two", duration_ms=200_000),
        Track(position="B1", title="Three", duration_ms=200_000),
    ),
)


def playhead_on(release: Release, track_index: int) -> Playhead:
    playhead = Playhead()
    track = release.tracks[track_index - 1]
    playhead.seed(
        Readings(Match(release=release, track=track, similarity=0.9)), IDENT, now=0.0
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
        Readings(Match(release=release, track=release.tracks[1], similarity=0.9)),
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

    assert playhead.advance_on_resume(now=199.0).advanced
    assert playing(playhead).track.position == "A2"
    assert playing(playhead).fingerprint_id is None
    assert playing(playhead).match_similarity is None


def test_resume_past_a_seeded_duration_verifies_instead_of_advancing() -> None:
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
        Readings(Match(release=release, track=release.tracks[0], similarity=0.9)),
        ident,
        now=0.0,
    )

    assert playhead.advance_on_resume(now=175.0) == Resume(
        GapProven.UNDECIDED, ask="arbitrate"
    )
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
    playhead = Playhead()

    playhead.seed(
        Readings(Match(release=RELEASE, track=RELEASE.tracks[1], similarity=0.9)),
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


# -- several readings of what is playing, narrowed until one is left ----------
# The pair that motivated this: one recording pressed on an EP and on an
# album, both on the shelf, with nothing in one clip to say which is playing.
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


def _ident(title: str) -> Identification:
    return Identification(
        title=title,
        artist="I Fight Dragons",
        album=None,
        fingerprint_id="x",
        duration_ms=219_000,
        play_offset_ms=0,
        confidence=94,
    )


def _at(release: Release, position: str) -> Match:
    track = next(t for t in release.tracks if t.position == position)
    return Match(release=release, track=track, similarity=1.0)


def _both() -> Readings:
    """What the collection answers with when it cannot tell them apart."""
    return Readings(_at(EP, "A2"), (_at(ALBUM, "B3"),))


def test_one_reading_is_settled() -> None:
    playhead = Playhead()
    playhead.seed(Readings(_at(EP, "A2")), _ident("Don't You"), now=0.0)

    assert playhead.settled
    assert playhead.context() == EP.ref(EP.tracks[1])


def test_two_readings_are_unsettled_and_answer_as_the_likeliest() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    assert not playhead.settled
    # The sinks are still told one thing, and it is the likeliest reading.
    assert playhead.context() == EP.ref(EP.tracks[1])
    snapshot = playhead.current_snapshot(now=0.0)
    assert snapshot is not None
    assert snapshot.discogs_release_id == EP.discogs_id


# The same album pressed across another side, which is what makes the two
# readings agree that a side is over and disagree about the record.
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


def test_the_record_is_over_only_where_every_reading_says_so() -> None:
    """Two readings can be pressed across a different number of sides, so
    agreeing that a side is over is no agreement that the record is."""
    playhead = Playhead()
    # Both readings are on the last track of a side, and only the EP has run
    # out of record: the deluxe pressing has another side to go.
    playhead.seed(
        Readings(_at(EP, "A3"), (_at(DELUXE, "B4"),)), _ident("Treadmill"), now=0.0
    )

    assert playhead.at_end_of_side(now=215.0)
    assert not playhead.at_end_of_record(now=215.0)


def test_the_record_is_over_where_both_readings_have_run_out() -> None:
    playhead = Playhead()
    playhead.seed(
        Readings(_at(EP, "A3"), (_at(ALBUM, "B4"),)), _ident("Treadmill"), now=0.0
    )

    assert playhead.at_end_of_record(now=215.0)


def test_an_unsettled_resume_asks_for_an_identification() -> None:
    # Advancing locally would step along a tracklist, and which tracklist is
    # the question the resume cannot answer.
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    assert playhead.advance_on_resume(now=220.0) == Resume(
        GapProven.REAL, ask="reidentify"
    )


def test_a_track_only_one_reading_has_settles_it() -> None:
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    # "The Faster The Treadmill..." follows A2 on the EP and is on no other
    # record, so the album's reading cannot explain it.
    playhead.seed(
        Readings(_at(EP, "A3")), _ident("The Faster the Treadmill"), now=220.0
    )

    assert playhead.settled
    assert playhead.context() == EP.ref(EP.tracks[2])


def test_a_reading_that_cannot_reach_the_next_track_is_dropped() -> None:
    # Both records have the track, but only one of them has it where the
    # needle could have got to from where that reading left off.
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    playhead.seed(
        Readings(_at(ALBUM, "B4"), (_at(EP, "A1"),)), _ident("Working"), now=220.0
    )

    assert playhead.settled
    assert playhead.context() == ALBUM.ref(ALBUM.tracks[1])


def test_an_identification_no_reading_explains_starts_again() -> None:
    # A different record went on. Nothing that was being read applies, so the
    # readings begin from the new answer rather than being narrowed to none.
    playhead = Playhead()
    playhead.seed(Readings(_at(EP, "A2")), _ident("Don't You"), now=0.0)

    playhead.seed(Readings(_at(ALBUM, "B4")), _ident("Working"), now=220.0)

    assert playhead.settled
    assert playhead.context() == ALBUM.ref(ALBUM.tracks[1])


def test_the_side_ends_only_where_every_reading_agrees() -> None:
    # A2 is mid-side on the EP while B3 is the album's last track: declaring
    # an end of side would turn the next inter-track gap into a run-out.
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    assert not playhead.at_end_of_side(now=300.0)


def test_readings_nothing_tells_apart_are_given_up_on() -> None:
    # Two records sharing every title would ask for an identification at
    # every boundary left in the side, forever.
    playhead = Playhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    verdicts = [playhead.advance_on_resume(now=t) for t in (220.0, 440.0, 660.0)]

    assert verdicts == [Resume(GapProven.REAL, ask="reidentify")] * 3
    assert not playhead.settled
    # The next one takes the likeliest reading and lets the side play on.
    playhead.advance_on_resume(now=880.0)
    assert playhead.settled
    assert playhead.context() is not None
