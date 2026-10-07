from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Reading, Readings
from ..collection.titles import TitleForm
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..journal import entries
from .identify_scheduler import Identified
from .playhead import NowPlaying, reachable_from


@dataclass(frozen=True)
class Accepted:
    readings: Readings
    identification: Identification
    low_confidence: bool = False
    """Admitted below ``min_confidence`` on owning the record."""


@dataclass(frozen=True)
class NotInCollection: ...


@dataclass(frozen=True)
class Rejected:
    """The reason is already journaled."""


Acceptance = Accepted | NotInCollection | Rejected


def accept(
    answer: Identified,
    *,
    identify_config: IdentifyConfig,
    now_playing: NowPlaying | None,
) -> Acceptance:
    identification, readings = answer.identification, answer.readings
    if not _meets_min_confidence(identification, readings, identify_config):
        return Rejected()
    if readings is None:
        journal.write(
            entries.IdentifyNoCollectionMatch(
                artist=identification.artist,
                title=identification.title,
                confidence=identification.confidence,
            )
        )
        return NotInCollection()
    if not _credit_agrees(identification, readings, identify_config, now_playing):
        return Rejected()
    allowed_readings = _allowed_by_playhead(
        identification, readings, identify_config, now_playing
    )
    if allowed_readings is None:
        return Rejected()
    return Accepted(
        readings=allowed_readings,
        identification=identification,
        low_confidence=_confidence_below(identification, identify_config.min_confidence)
        is not None,
    )


def _meets_min_confidence(
    identification: Identification,
    readings: Readings | None,
    identify_config: IdentifyConfig,
) -> bool:
    in_collection = readings is not None
    # A form derived from the title admits more than the title did: without
    # its qualifier, any recording whose title ends in one matches the plain
    # title, and a qualifier scored as a title matches a plain track named
    # the same on any record. Owning the record buys such a reading nothing,
    # unless what it matched exactly is a name that is one artist's work
    # alone, which admits one work however the form was derived.
    title_form = (
        TitleForm.AS_GIVEN if readings is None else readings.likeliest.title_form
    )
    admits_one = readings is not None and _names_their_work(readings.likeliest)
    min_confidence = (
        identify_config.min_confidence_in_collection
        if in_collection and (title_form is TitleForm.AS_GIVEN or admits_one)
        else identify_config.min_confidence
    )
    confidence = _confidence_below(identification, min_confidence)
    if confidence is None:
        return True
    journal.write(
        entries.IdentifyBelowMinConfidence(
            artist=identification.artist,
            title=identification.title,
            confidence=confidence,
            min_confidence=min_confidence,
            in_collection=in_collection,
            title_form=title_form,
        )
    )
    return False


def _credit_agrees(
    identification: Identification,
    readings: Readings,
    identify_config: IdentifyConfig,
    now_playing: NowPlaying | None,
) -> bool:
    confidence = _confidence_below(identification, identify_config.min_confidence)
    if confidence is None:
        return True
    reading = readings.likeliest
    bar = (
        _MIN_CREDIT_AGREEMENT
        if _constrains(reading, now_playing)
        else _UNCORROBORATED_CREDIT_AGREEMENT
    )
    if reading.artist_similarity >= bar:
        return True
    credited = reading.track.artists or (reading.release.artist,)
    if _names_their_work(reading):
        journal.write(
            entries.IdentifyCreditWaived(
                confidence=confidence,
                identified=identification.artist,
                credited=", ".join(credited),
                title=reading.track.title,
            )
        )
        return True
    journal.write(
        entries.IdentifyRejectedCredit(
            confidence=confidence,
            identified=identification.artist,
            credited=", ".join(credited),
            agreement=round(reading.artist_similarity, 2),
            required=bar,
        )
    )
    return False


def _names_their_work(reading: Reading) -> bool:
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
# word order 0.49. Where the now_playing also checks the reading, the bar sits in
# the gap. Where the credit is the whole check, it rises past the reordered
# credit too, because rejecting a right answer costs the attempt.
_MIN_CREDIT_AGREEMENT = 0.6
_UNCORROBORATED_CREDIT_AGREEMENT = 0.8


def _allowed_by_playhead(
    identification: Identification,
    readings: Readings,
    identify_config: IdentifyConfig,
    now_playing: NowPlaying | None,
) -> Readings | None:
    confidence = _confidence_below(identification, identify_config.min_confidence)
    if confidence is None:
        return readings
    if not _reachable_from_playhead(readings.likeliest, now_playing):
        journal.write(
            entries.IdentifyRejectedUnreachable(
                confidence=confidence,
                matched=readings.likeliest.track.position,
                playhead=now_playing.track.position if now_playing else "",
            )
        )
        return None
    return readings


def _confidence_below(identification: Identification, bar: float) -> float | None:
    if identification.confidence is None or identification.confidence >= bar:
        return None
    return identification.confidence


def _reachable_from_playhead(reading: Reading, now_playing: NowPlaying | None) -> bool:
    if now_playing is None or not _constrains(reading, now_playing):
        return True
    return reachable_from(reading, now_playing)


def _constrains(reading: Reading, now_playing: NowPlaying | None) -> bool:
    return (
        now_playing is not None
        and reading.release.discogs_id == now_playing.release.discogs_id
    )
