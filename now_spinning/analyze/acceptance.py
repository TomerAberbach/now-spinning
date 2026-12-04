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
            entries.IdentifyNotInCollection(
                artist=identification.artist,
                title=identification.title,
                confidence=identification.confidence,
            )
        )
        return NotInCollection()
    low_confidence = _confidence_below(identification, identify_config.min_confidence)
    if low_confidence is None:
        return Accepted(readings)
    reading = _reachable(readings, now_playing) or readings.likeliest
    if not _credit_agrees(
        identification,
        reading,
        low_confidence,
        corroborated=_on_release(reading, now_playing),
    ):
        return Rejected()
    if not _allowed_by_playhead(reading, low_confidence, now_playing):
        return Rejected()
    return Accepted(readings, low_confidence=True)


def _meets_min_confidence(
    identification: Identification,
    readings: Readings | None,
    identify_config: IdentifyConfig,
) -> bool:
    in_collection = readings is not None
    # A form derived from the title admits more than the title did: without
    # its qualifier, any identification whose title ends in one matches the plain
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


def _confidence_below(identification: Identification, bar: float) -> float | None:
    if identification.confidence is None or identification.confidence >= bar:
        return None
    return identification.confidence


def _reachable(readings: Readings, now_playing: NowPlaying | None) -> Reading | None:
    if now_playing is None:
        return None
    return next(
        (reading for reading in readings.all if reachable_from(reading, now_playing)),
        None,
    )


def _on_release(reading: Reading, now_playing: NowPlaying | None) -> bool:
    return (
        now_playing is not None
        and reading.release.discogs_id == now_playing.release.discogs_id
    )


def _credit_agrees(
    identification: Identification,
    reading: Reading,
    confidence: float,
    *,
    corroborated: bool,
) -> bool:
    bar = _MIN_CREDIT_AGREEMENT if corroborated else _UNCORROBORATED_CREDIT_AGREEMENT
    if reading.artist_similarity >= bar:
        return True
    credited = reading.release.credit(reading.track)
    if _names_their_work(reading):
        journal.write(
            entries.IdentifyCreditWaived(
                confidence=confidence,
                identified=identification.artist,
                credited=credited,
                title=reading.track.title,
            )
        )
        return True
    journal.write(
        entries.IdentifyRejectedCredit(
            confidence=confidence,
            identified=identification.artist,
            credited=credited,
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
# word order 0.49. Where the playhead also checks the reading, the bar sits in
# the gap. Where the credit is the whole check, it rises past the reordered
# credit too, because rejecting a right answer costs the attempt.
_MIN_CREDIT_AGREEMENT = 0.6
_UNCORROBORATED_CREDIT_AGREEMENT = 0.8


def _allowed_by_playhead(
    reading: Reading, confidence: float, now_playing: NowPlaying | None
) -> bool:
    if now_playing is None or reachable_from(reading, now_playing):
        return True
    on_release = _on_release(reading, now_playing)
    # A playhead on the wrong release is corrected by a reading of another.
    if not on_release and not now_playing.release_confirmed:
        return True
    journal.write(
        entries.IdentifyRejectedUnreachable(
            confidence=confidence,
            reading=reading.track.position,
            playhead=now_playing.track.position,
            release_id=None if on_release else reading.release.discogs_id,
        )
    )
    return False
