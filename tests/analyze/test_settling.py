"""Holding several readings of what is playing, and narrowing them."""

from now_spinning.analyze.playhead import ResumeVerdict
from now_spinning.analyze.settling import SettlingPlayhead
from now_spinning.collection.collection import Match, Matches
from now_spinning.collection.release import Release, Track
from now_spinning.identify.identification import Identification

# The pair that motivated this: one recording pressed on an EP and on an
# album, both on the shelf, with nothing in one clip to say which is playing.
EP = Release(
    discogs_id=17542006,
    title="Cool Is Just A Number",
    artist="I Fight Dragons",
    tracks=(
        Track("A1", 1, "Power Up (Intro)", 60_000),
        Track("A2", 2, "Don't You?", 219_000),
        Track("A3", 3, "The Faster The Treadmill...", 223_000),
    ),
)
ALBUM = Release(
    discogs_id=25144504,
    title="KABOOM!",
    artist="I Fight Dragons",
    tracks=(
        Track("B3", 11, "Don't You?", 225_000),
        Track("B4", 12, "Working", 180_000),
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


def _both() -> Matches:
    """What the collection answers with when it cannot tell them apart."""
    return (_at(EP, "A2"), _at(ALBUM, "B3"))


def test_one_reading_is_settled_and_delegates() -> None:
    playhead = SettlingPlayhead()
    playhead.seed((_at(EP, "A2"),), _ident("Don't You"), now=0.0)

    assert playhead.settled
    assert playhead.context() == EP.ref(EP.tracks[1])


def test_two_readings_are_unsettled_and_answer_as_the_likeliest() -> None:
    playhead = SettlingPlayhead()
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
        Track("B3", 11, "Don't You?", 225_000),
        Track("B4", 12, "The Faster The Treadmill...", 223_000),
        Track("C1", 13, "Working", 180_000),
    ),
)


def test_the_record_is_over_only_where_every_reading_says_so() -> None:
    """Two readings can be pressed across a different number of sides, so
    agreeing that a side is over is no agreement that the record is."""
    playhead = SettlingPlayhead()
    # Both readings are on the last track of a side, and only the EP has run
    # out of record: the deluxe pressing has another side to go.
    playhead.seed((_at(EP, "A3"), _at(DELUXE, "B4")), _ident("Treadmill"), now=0.0)

    assert playhead.at_end_of_side(now=215.0)
    assert not playhead.at_end_of_record(now=215.0)


def test_the_record_is_over_where_both_readings_have_run_out() -> None:
    playhead = SettlingPlayhead()
    playhead.seed((_at(EP, "A3"), _at(ALBUM, "B4")), _ident("Treadmill"), now=0.0)

    assert playhead.at_end_of_record(now=215.0)


def test_an_unsettled_resume_asks_for_an_identification() -> None:
    # Advancing locally would step along a tracklist, and which tracklist is
    # the question the resume cannot answer.
    playhead = SettlingPlayhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    assert playhead.advance_on_resume(now=220.0) is ResumeVerdict.REIDENTIFY


def test_a_track_only_one_reading_has_settles_it() -> None:
    playhead = SettlingPlayhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    # "The Faster The Treadmill..." follows A2 on the EP and is on no other
    # record, so the album's reading cannot explain it.
    playhead.seed((_at(EP, "A3"),), _ident("The Faster the Treadmill"), now=220.0)

    assert playhead.settled
    assert playhead.context() == EP.ref(EP.tracks[2])


def test_a_reading_that_cannot_reach_the_next_track_is_dropped() -> None:
    # Both records have the track, but only one of them has it where the
    # needle could have got to from where that reading left off.
    playhead = SettlingPlayhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    playhead.seed((_at(ALBUM, "B4"), _at(EP, "A1")), _ident("Working"), now=220.0)

    assert playhead.settled
    assert playhead.context() == ALBUM.ref(ALBUM.tracks[1])


def test_an_identification_no_reading_explains_starts_again() -> None:
    # A different record went on. Nothing that was being read applies, so the
    # readings begin from the new answer rather than being narrowed to none.
    playhead = SettlingPlayhead()
    playhead.seed((_at(EP, "A2"),), _ident("Don't You"), now=0.0)

    playhead.seed((_at(ALBUM, "B4"),), _ident("Working"), now=220.0)

    assert playhead.settled
    assert playhead.context() == ALBUM.ref(ALBUM.tracks[1])


def test_the_side_ends_only_where_every_reading_agrees() -> None:
    # A2 is mid-side on the EP while B3 is the album's last track: declaring
    # an end of side would turn the next inter-track gap into a run-out.
    playhead = SettlingPlayhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    assert not playhead.at_end_of_side(now=300.0)


def test_readings_nothing_tells_apart_are_given_up_on() -> None:
    # Two records sharing every title would ask for an identification at
    # every boundary left in the side, forever.
    playhead = SettlingPlayhead()
    playhead.seed(_both(), _ident("Don't You"), now=0.0)

    verdicts = [playhead.advance_on_resume(now=t) for t in (220.0, 440.0, 660.0)]

    assert verdicts == [ResumeVerdict.REIDENTIFY] * 3
    assert not playhead.settled
    # The next one takes the likeliest reading and lets the side play on.
    playhead.advance_on_resume(now=880.0)
    assert playhead.settled
    assert playhead.context() is not None
