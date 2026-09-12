"""Weighing an identification: the confidence bars, and the playhead's reach."""

from dataclasses import replace

from now_spinning.analyze.acceptance import Accepted, NotInCollection, verdict_for
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.analyze.scheduler import IdentifyAnswer
from now_spinning.collection.collection import Match, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.config import Config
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
    title="One",
    artist="Artist",
    album="Album",
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    confidence=90,
)
_CONFIG = Config().identify


def _verdict(
    confidence: float,
    *,
    readings: Readings | None,
    playhead: NowPlaying | None = None,
) -> Accepted | NotInCollection | object:
    ident = replace(IDENT, confidence=confidence)
    answer = IdentifyAnswer(
        ident=ident,
        resolved=readings,
        candidates=(ident,),
        attempt=0,
        captured_at=0.0,
        clip_s=12.0,
    )
    return verdict_for(answer, config=_CONFIG, playhead=playhead)


# -- the confidence bars ------------------------------------------------------------


def _accepts(confidence: float, *, in_collection: bool) -> bool:
    readings = (
        Readings(
            Match(
                release=RELEASE,
                track=RELEASE.tracks[0],
                similarity=0.9,
                artist_similarity=1.0,
            ),
        )
        if in_collection
        else None
    )
    return isinstance(_verdict(confidence, readings=readings), Accepted)


def test_low_confidence_accepted_when_release_is_in_the_collection() -> None:
    # Real sessions: correct collection-confirmed guesses at 31 and 40.
    assert _accepts(31, in_collection=True)


def test_low_confidence_rejected_without_a_collection_match() -> None:
    assert not _accepts(42, in_collection=False)


def test_confidence_below_collection_bar_rejected_even_with_a_match() -> None:
    assert not _accepts(20, in_collection=True)


def test_confident_identification_still_accepted() -> None:
    assert _accepts(90, in_collection=True)


def test_a_confident_fingerprint_no_release_matched_is_not_in_collection() -> None:
    # The one verdict that is neither: the caller holds it for a collection
    # that might yet grow into it.
    assert isinstance(_verdict(90, readings=None), NotInCollection)


def test_no_fingerprint_at_all_is_rejected() -> None:
    answer: IdentifyAnswer = IdentifyAnswer(
        ident=None,
        resolved=None,
        candidates=(),
        attempt=0,
        captured_at=0.0,
        clip_s=12.0,
    )
    assert not isinstance(verdict_for(answer, config=_CONFIG, playhead=None), Accepted)


# -- a weak acceptance must land where the needle could have got to -----------------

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


def _match(index: int) -> Readings:
    return Readings(
        Match(
            release=_SUITE,
            track=_SUITE.tracks[index - 1],
            similarity=0.9,
            artist_similarity=1.0,
        ),
    )


def _lands_on(index: int, *, confidence: float, playhead: int | None = None) -> bool:
    """Weigh a match on track ``index`` with the playhead sitting on ``playhead``."""
    tracked = (
        None
        if playhead is None
        else NowPlaying(
            release=_SUITE, track=_SUITE.tracks[playhead - 1], started_at=0.0
        )
    )
    return isinstance(
        _verdict(confidence, readings=_match(index), playhead=tracked), Accepted
    )


def test_weak_acceptance_on_the_tracked_track_is_accepted() -> None:
    assert _lands_on(2, confidence=_WEAK, playhead=2)


def test_weak_acceptance_on_the_next_track_is_accepted() -> None:
    assert _lands_on(3, confidence=_WEAK, playhead=2)


def test_weak_acceptance_jumping_backwards_loses_to_the_playhead() -> None:
    # The needle cannot have gone from track 4 back to track 2 unaided; on a
    # record of variations a weak identification matches the wrong track easily.
    assert not _lands_on(2, confidence=_WEAK, playhead=4)


def test_weak_acceptance_skipping_a_track_loses_to_the_playhead() -> None:
    assert not _lands_on(4, confidence=_WEAK, playhead=2)


def test_confident_match_may_land_anywhere() -> None:
    # A lift and re-drop mid-side; only weak acceptances defer to the playhead.
    assert _lands_on(2, confidence=90, playhead=4)


def test_weak_acceptance_is_unconstrained_before_anything_is_tracked() -> None:
    assert _lands_on(4, confidence=_WEAK, playhead=None)


def test_a_weak_acceptance_on_another_release_is_unconstrained() -> None:
    # A different record went on, so the playhead constrains nothing.
    other = replace(_SUITE, discogs_id=2)
    tracked = NowPlaying(release=other, track=other.tracks[3], started_at=0.0)
    assert isinstance(_verdict(_WEAK, readings=_match(1), playhead=tracked), Accepted)


def test_a_weak_match_with_no_playhead_is_held_to_a_higher_credit_bar() -> None:
    # A real session: side A's first track was never identified, so the
    # second one's answer, at the floor confidence of 25, arrived with no
    # playhead to hold it to a position. The credit is then the whole of the
    # check.
    partly = Readings(
        Match(
            release=_SUITE,
            track=_SUITE.tracks[3],
            similarity=0.9,
            artist_similarity=0.7,
        ),
    )

    assert not isinstance(_verdict(_WEAK, readings=partly, playhead=None), Accepted)
    # The same credit stands while the playhead holds the match to the track
    # beside the needle.
    tracked = NowPlaying(release=_SUITE, track=_SUITE.tracks[2], started_at=0.0)
    assert isinstance(_verdict(_WEAK, readings=partly, playhead=tracked), Accepted)


def test_a_credit_a_catalogue_spelled_differently_still_clears_the_higher_bar() -> None:
    # The bar stops short of what whole-word containment scores, because a
    # genuine credit can miss that: "Armstrong, Ella Fitzgerald" against
    # "Ella Fitzgerald & Louis Armstrong" scores 0.49, and dropping a correct
    # answer costs the attempt and can leave the side unidentified.
    spelled = Readings(
        Match(
            release=_SUITE,
            track=_SUITE.tracks[3],
            similarity=0.9,
            artist_similarity=0.85,
        ),
    )

    assert isinstance(_verdict(_WEAK, readings=spelled, playhead=None), Accepted)


def test_a_dropped_qualifier_match_must_clear_the_full_bar() -> None:
    # A real session: a live Doors recording at confidence 25 matched a
    # record's "Money" once its qualifier was thrown away, and the
    # in-collection floor is 25. The title it matched is not one the
    # identification claimed, so owning the record buys it nothing.
    relaxed = Readings(
        Match(
            release=RELEASE,
            track=RELEASE.tracks[0],
            similarity=1.0,
            dropped_qualifier=True,
        ),
    )

    assert not isinstance(_verdict(25, readings=relaxed), Accepted)
    # Confident enough on its own, it still stands.
    assert isinstance(_verdict(90, readings=relaxed), Accepted)


def test_a_weak_match_credited_to_someone_else_is_dropped() -> None:
    # A real session: a live Doors recording at confidence 25 matched a
    # record's "Money". Owning the record is what lets a weak match through,
    # and a record credited to someone else is not the one it named.
    wrong_act = Readings(
        Match(
            release=RELEASE,
            track=RELEASE.tracks[0],
            similarity=1.0,
            artist_similarity=0.42,
        ),
    )

    assert not isinstance(_verdict(25, readings=wrong_act), Accepted)
    # A confident fingerprint outweighs a credit either catalogue may have
    # entered differently.
    assert isinstance(_verdict(90, readings=wrong_act), Accepted)
