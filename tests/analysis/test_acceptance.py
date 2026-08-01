"""Weighing an identification: the score bars, and the playhead's reach."""

from dataclasses import replace

from record_keeper.analysis.acceptance import Accepted, NotInCollection, verdict_for
from record_keeper.analysis.tracker import NowPlaying
from record_keeper.catalog.collection import Match
from record_keeper.catalog.release import Release, Track
from record_keeper.config import Config
from record_keeper.identify.identification import Identification
from record_keeper.identify.scheduler import Answer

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
    fingerprint_id="x",
    duration_ms=200_000,
    play_offset_ms=0,
    score=90,
)
_CONFIG = Config().identify


def _verdict(
    score: float, *, match: Match | None, playhead: NowPlaying | None = None
) -> Accepted | NotInCollection | object:
    answer = Answer(
        ident=replace(IDENT, score=score), resolved=match, attempt=0, captured_at=0.0
    )
    return verdict_for(answer, config=_CONFIG, playhead=playhead)


# -- the score bars ------------------------------------------------------------


def _accepts(score: float, *, in_collection: bool) -> bool:
    match = (
        Match(release=RELEASE, track=RELEASE.tracks[0], score=0.9)
        if in_collection
        else None
    )
    return isinstance(_verdict(score, match=match), Accepted)


def test_low_score_accepted_when_release_is_in_the_collection() -> None:
    # Real sessions: correct collection-confirmed guesses at 31 and 40.
    assert _accepts(31, in_collection=True)


def test_low_score_rejected_without_a_collection_match() -> None:
    assert not _accepts(42, in_collection=False)


def test_score_below_collection_bar_rejected_even_with_a_match() -> None:
    assert not _accepts(20, in_collection=True)


def test_confident_score_still_accepted() -> None:
    assert _accepts(90, in_collection=True)


def test_a_confident_fingerprint_no_release_matched_is_not_in_collection() -> None:
    # The one verdict that is neither: the caller holds it for a collection
    # that might yet grow into it.
    assert isinstance(_verdict(90, match=None), NotInCollection)


def test_no_fingerprint_at_all_is_rejected() -> None:
    answer: Answer[Match] = Answer(
        ident=None, resolved=None, attempt=0, captured_at=0.0
    )
    assert not isinstance(verdict_for(answer, config=_CONFIG, playhead=None), Accepted)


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
# Below min_score (50) but above min_score_in_collection (25): the band
# where owning the record is what carries the match.
_WEAK = 31


def _match(index: int) -> Match:
    return Match(release=_SUITE, track=_SUITE.tracks[index - 1], score=0.9)


def _lands_on(index: int, *, score: float, playhead: int | None = None) -> bool:
    """Weigh a match on track ``index`` with the playhead sitting on ``playhead``."""
    tracked = (
        None
        if playhead is None
        else NowPlaying(
            release=_SUITE, track=_SUITE.tracks[playhead - 1], started_at=0.0
        )
    )
    return isinstance(_verdict(score, match=_match(index), playhead=tracked), Accepted)


def test_weak_match_on_the_tracked_track_is_accepted() -> None:
    assert _lands_on(2, score=_WEAK, playhead=2)


def test_weak_match_on_the_next_track_is_accepted() -> None:
    assert _lands_on(3, score=_WEAK, playhead=2)


def test_weak_match_jumping_backwards_loses_to_the_playhead() -> None:
    # The needle cannot have gone from track 4 back to track 2 unaided; on a
    # record of variations a weak fingerprint matches the wrong track easily.
    assert not _lands_on(2, score=_WEAK, playhead=4)


def test_weak_match_skipping_a_track_loses_to_the_playhead() -> None:
    assert not _lands_on(4, score=_WEAK, playhead=2)


def test_confident_match_may_land_anywhere() -> None:
    # A lift and re-drop mid-side; only weak matches defer to the playhead.
    assert _lands_on(2, score=90, playhead=4)


def test_weak_match_is_unconstrained_before_anything_is_tracked() -> None:
    assert _lands_on(4, score=_WEAK, playhead=None)


def test_a_weak_match_on_another_release_is_unconstrained() -> None:
    # A different record went on, so the playhead constrains nothing.
    other = replace(_SUITE, discogs_id=2)
    tracked = NowPlaying(release=other, track=other.tracks[3], started_at=0.0)
    assert isinstance(_verdict(_WEAK, match=_match(1), playhead=tracked), Accepted)
