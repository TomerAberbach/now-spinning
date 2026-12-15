"""The bars an identification must clear. Put one here when both the resolver and
acceptance apply it, so that the resolver never prefers what acceptance rejects."""

from __future__ import annotations

from ..collection.collection import Reading
from ..collection.titles import TitleForm
from ..config import IdentifyConfig
from ..identify.identification import Identification


def clears(identification: Identification, min_confidence: float) -> bool:
    """An identification of unknown confidence clears every bar."""
    return (
        identification.confidence is None or identification.confidence >= min_confidence
    )


def min_confidence_for(reading: Reading, identify_config: IdentifyConfig) -> float:
    # A form derived from the title admits more than the title did: without
    # its qualifier, any identification whose title ends in one matches the plain
    # title, and a qualifier scored as a title matches a plain track named
    # the same on any record. Owning the record buys such a reading nothing,
    # unless what it matched exactly is a name that is one artist's work
    # alone, which admits one work however the form was derived.
    if reading.title_form is TitleForm.AS_GIVEN or names_their_work(reading):
        return identify_config.min_confidence_in_collection
    return identify_config.min_confidence


def credit_agrees(reading: Reading, *, corroborated: bool) -> bool:
    """Whether the credit lets a weak identification stand. ``corroborated`` is
    whether the release is the one already playing."""
    return reading.artist_similarity >= min_credit_agreement(
        corroborated=corroborated
    ) or names_their_work(reading)


def min_credit_agreement(*, corroborated: bool) -> float:
    return _MIN_CREDIT_AGREEMENT if corroborated else _UNCORROBORATED_CREDIT_AGREEMENT


def names_their_work(reading: Reading) -> bool:
    """Whether the name the track was found by, matched whole, names the
    credited artist's work and nobody else's, in which case a credit that
    disagrees is a cover of it. A variant of the name or a medley part
    matched something other than the name, and what was learned is about the
    name."""
    return (
        reading.matched_whole
        and reading.medley_part is None
        and reading.track.work is not None
        and reading.track.work.unambiguous_as(reading.found_as)
    )


# Measured over real sessions: every genuine credit scores 1.0 once
# normalized, the worst wrong one 0.42, and a genuine credit in a different
# word order 0.49. Where the playhead also checks the reading, the bar sits in
# the gap. Where the credit is the whole check, it rises past the reordered
# credit too, because rejecting a right answer costs the attempt.
_MIN_CREDIT_AGREEMENT = 0.6
_UNCORROBORATED_CREDIT_AGREEMENT = 0.8
