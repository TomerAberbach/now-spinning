from dataclasses import replace

import pytest

from now_spinning.analyze.acceptance import (
    Accepted,
    NotInCollection,
    Rejected,
    accept,
)
from now_spinning.analyze.identify_scheduler import Identified
from now_spinning.analyze.playhead import NowPlaying
from now_spinning.collection.collection import Reading, Readings
from now_spinning.collection.release import Release, Track
from now_spinning.collection.titles import TitleForm
from now_spinning.collection.work import WorkFacts, WorkName
from now_spinning.config import Config
from now_spinning.identify.identification import Identification


def test_low_confidence_accepted_when_release_is_in_the_collection() -> None:
    assert _accepts(31, in_collection=True)


def test_confidence_below_collection_bar_rejected_even_with_readings() -> None:
    assert not _accepts(20, in_collection=True)


def test_confident_identification_still_accepted() -> None:
    assert _accepts(90, in_collection=True)


@pytest.mark.parametrize(("confidence", "low_confidence"), [(31, True), (90, False)])
def test_an_acceptance_says_whether_owning_the_record_admitted_it(
    confidence: float, low_confidence: bool
) -> None:
    acceptance = _acceptance(confidence, readings=_readings(1))

    assert isinstance(acceptance, Accepted)
    assert acceptance.low_confidence is low_confidence


def _accepts(confidence: float, *, in_collection: bool) -> bool:
    readings = (
        Readings(
            Reading(
                release=RELEASE,
                track=RELEASE.tracks[0],
                title_similarity=0.9,
                artist_similarity=1.0,
            ),
        )
        if in_collection
        else None
    )
    return isinstance(_acceptance(confidence, readings=readings), Accepted)


@pytest.mark.parametrize(("confidence", "low_confidence"), [(31, True), (90, False)])
def test_a_fingerprint_found_in_no_release_awaits_the_collection_above_its_bar(
    confidence: float, low_confidence: bool
) -> None:
    acceptance = _acceptance(confidence, readings=None)

    assert acceptance == NotInCollection(low_confidence=low_confidence)


def test_a_fingerprint_below_the_collection_bar_found_in_no_release_is_rejected() -> (
    None
):
    acceptance = _acceptance(20, readings=None)

    assert acceptance == Rejected()


def test_weak_acceptance_on_the_tracked_track_is_accepted() -> None:
    assert _lands_on(2, confidence=_WEAK, tracked_index=2)


def test_weak_acceptance_on_the_next_track_is_accepted() -> None:
    assert _lands_on(3, confidence=_WEAK, tracked_index=2)


def test_weak_acceptance_jumping_backwards_loses_to_the_playhead() -> None:
    assert not _lands_on(2, confidence=_WEAK, tracked_index=4)


def test_weak_acceptance_skipping_a_track_loses_to_the_playhead() -> None:
    assert not _lands_on(4, confidence=_WEAK, tracked_index=2)


def test_a_confident_identification_may_land_anywhere() -> None:
    assert _lands_on(2, confidence=90, tracked_index=4)


def test_weak_acceptance_is_unconstrained_before_anything_is_tracked() -> None:
    assert _lands_on(4, confidence=_WEAK, tracked_index=None)


def _lands_on(
    index: int, *, confidence: float, tracked_index: int | None = None
) -> bool:
    now_playing = (
        None
        if tracked_index is None
        else NowPlaying(
            release=_SUITE, track=_SUITE.tracks[tracked_index - 1], started_at=0.0
        )
    )
    return isinstance(
        _acceptance(confidence, readings=_readings(index), now_playing=now_playing),
        Accepted,
    )


@pytest.mark.parametrize(
    ("confidence", "release_confirmed", "accepted"),
    [(31, False, True), (31, True, False), (90, True, True)],
    ids=["weak-before-confirmed", "weak-after-confirmed", "confident"],
)
def test_only_a_confident_identification_leaves_a_confirmed_release(
    confidence: float, release_confirmed: bool, accepted: bool
) -> None:
    other_release = replace(_SUITE, discogs_id=2)
    now_playing = NowPlaying(
        release=other_release,
        track=other_release.tracks[3],
        started_at=0.0,
        release_confirmed=release_confirmed,
    )

    acceptance = _acceptance(confidence, readings=_readings(1), now_playing=now_playing)

    assert isinstance(acceptance, Accepted) is accepted


def test_a_weak_identification_of_two_releases_is_accepted_for_the_one_playing() -> (
    None
):
    other_release = replace(_SUITE, discogs_id=2)
    now_playing = NowPlaying(
        release=_SUITE,
        track=_SUITE.tracks[0],
        started_at=0.0,
        release_confirmed=True,
    )
    # Between the credit bar (0.6) and the uncorroborated one (0.8)
    on_playing = replace(_readings(2).likeliest, artist_similarity=0.7)
    on_other = replace(on_playing, release=other_release)

    acceptance = _acceptance(
        _WEAK, readings=Readings(on_other, (on_playing,)), now_playing=now_playing
    )

    assert isinstance(acceptance, Accepted)


def _readings(index: int) -> Readings:
    return Readings(
        Reading(
            release=_SUITE,
            track=_SUITE.tracks[index - 1],
            title_similarity=0.9,
            artist_similarity=1.0,
        ),
    )


def test_a_weak_identification_with_no_playhead_must_clear_a_higher_credit_bar() -> (
    None
):
    partly_agreeing_readings = Readings(
        Reading(
            release=_SUITE,
            track=_SUITE.tracks[3],
            title_similarity=0.9,
            # Between the credit bar (0.6) and the uncorroborated one (0.8)
            artist_similarity=0.7,
        ),
    )

    assert not isinstance(
        _acceptance(_WEAK, readings=partly_agreeing_readings, now_playing=None),
        Accepted,
    )
    now_playing = NowPlaying(release=_SUITE, track=_SUITE.tracks[2], started_at=0.0)
    assert isinstance(
        _acceptance(_WEAK, readings=partly_agreeing_readings, now_playing=now_playing),
        Accepted,
    )


def test_a_credit_a_catalogue_spelled_differently_still_clears_the_higher_bar() -> None:
    respelled_readings = Readings(
        Reading(
            release=_SUITE,
            track=_SUITE.tracks[3],
            title_similarity=0.9,
            artist_similarity=0.85,  # past the uncorroborated credit bar (0.8)
        ),
    )

    assert isinstance(
        _acceptance(_WEAK, readings=respelled_readings, now_playing=None), Accepted
    )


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
_IDENTIFY_CONFIG = Config().identify

_SUITE = Release(
    discogs_id=1,
    title="Title",
    artist="Artist",
    tracks=tuple(
        Track(position=f"A{i}", index=i, title=f"T{i}", duration_ms=200_000)
        for i in range(1, 5)
    ),
)


@pytest.mark.parametrize("title_form", [TitleForm.UNQUALIFIED, TitleForm.QUALIFIER])
def test_a_reading_of_a_derived_title_must_clear_the_full_bar(
    title_form: TitleForm,
) -> None:
    relaxed_readings = Readings(
        Reading(
            release=RELEASE,
            track=RELEASE.tracks[0],
            title_similarity=1.0,
            title_form=title_form,
        ),
    )

    assert not isinstance(_acceptance(25, readings=relaxed_readings), Accepted)
    assert isinstance(_acceptance(90, readings=relaxed_readings), Accepted)


def test_a_weak_identification_credited_to_someone_else_is_rejected() -> None:
    wrong_act_readings = Readings(
        Reading(
            release=RELEASE,
            track=RELEASE.tracks[0],
            title_similarity=1.0,
            artist_similarity=0.42,  # below the credit bar (0.6)
        ),
    )

    assert not isinstance(_acceptance(25, readings=wrong_act_readings), Accepted)
    assert isinstance(_acceptance(90, readings=wrong_act_readings), Accepted)


def test_a_cover_of_a_title_that_names_the_artists_work_alone_is_accepted() -> None:
    readings = _cover_readings(work=WorkFacts(unambiguous=True))

    assert isinstance(_acceptance(_WEAK, readings=readings), Accepted)


def _cover_readings(
    *,
    work: WorkFacts | None,
    title_form: TitleForm = TitleForm.AS_GIVEN,
    medley_part: int | None = None,
    matched_whole: bool = True,
    found_as: str | None = None,
) -> Readings:
    suite = replace(RELEASE.tracks[0], work=work)
    return Readings(
        Reading(
            release=replace(RELEASE, tracks=(suite, RELEASE.tracks[1])),
            track=suite,
            title_similarity=1.0,
            artist_similarity=0.13,  # a pianist covering the composer's piece
            title_form=title_form,
            medley_part=medley_part,
            matched_whole=matched_whole,
            found_as=found_as,
        ),
    )


@pytest.mark.parametrize(
    "readings",
    [
        _cover_readings(work=None),
        _cover_readings(work=WorkFacts(unambiguous=False)),
        _cover_readings(work=WorkFacts(unambiguous=True), matched_whole=False),
        _cover_readings(work=WorkFacts(unambiguous=True), medley_part=1),
    ],
    ids=["nothing-learned", "ambiguous", "a-variant", "medley-part"],
)
def test_a_disagreeing_credit_stands_unless_the_whole_title_names_their_work(
    readings: Readings,
) -> None:
    assert not isinstance(_acceptance(_WEAK, readings=readings), Accepted)


def test_a_cover_found_by_an_other_name_is_judged_by_that_name() -> None:
    shared = WorkFacts(unambiguous=True, names=(WorkName("Uno", unambiguous=False),))
    theirs_alone = WorkFacts(unambiguous=False, names=(WorkName("Uno", True),))

    assert not isinstance(
        _acceptance(_WEAK, readings=_cover_readings(work=shared, found_as="Uno")),
        Accepted,
    )
    assert isinstance(
        _acceptance(_WEAK, readings=_cover_readings(work=theirs_alone, found_as="Uno")),
        Accepted,
    )


def test_a_derived_form_onto_a_name_that_is_one_artists_work_takes_the_lower_bar() -> (
    None
):
    readings = _cover_readings(
        work=WorkFacts(unambiguous=True), title_form=TitleForm.QUALIFIER
    )

    assert isinstance(_acceptance(_WEAK, readings=readings), Accepted)
    assert not isinstance(
        _acceptance(
            _WEAK,
            readings=_cover_readings(
                work=WorkFacts(unambiguous=False), title_form=TitleForm.QUALIFIER
            ),
        ),
        Accepted,
    )


def _acceptance(
    confidence: float,
    *,
    readings: Readings | None,
    now_playing: NowPlaying | None = None,
) -> Accepted | NotInCollection | object:
    identification = replace(IDENTIFICATION, confidence=confidence)
    answer = Identified(
        identification=identification,
        readings=readings,
        identifications=(identification,),
        captured_at=0.0,
        clip_s=12.0,
    )
    return accept(answer, identify_config=_IDENTIFY_CONFIG, now_playing=now_playing)


_WEAK = 31
"""Above min_confidence_in_collection (25), below min_confidence (50)."""
