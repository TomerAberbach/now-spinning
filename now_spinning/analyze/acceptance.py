from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Reading, Readings
from ..collection.titles import TitleForm
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..journal import entries
from .bars import min_confidence_for, min_credit_agreement, names_their_work
from .identify_scheduler import Identified
from .playhead import NowPlaying, reachable_from


@dataclass(frozen=True)
class Accepted:
    readings: Readings
    low_confidence: bool = False
    """Admitted below ``min_confidence`` on owning the record."""


@dataclass(frozen=True)
class NotInCollection:
    low_confidence: bool = False
    """Below ``min_confidence``, so the answer waits for the collection to gain
    its record without standing as what the track was identified as."""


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
    low_confidence = _confidence_below(identification, identify_config.min_confidence)
    if readings is None:
        journal.write(
            entries.IdentifyNotInCollection(
                artist=identification.artist,
                title=identification.title,
                confidence=identification.confidence,
                low_confidence=low_confidence is not None or None,
            )
        )
        return NotInCollection(low_confidence=low_confidence is not None)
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
    if readings is None:
        # The bar a reading of the title as given would clear, because the
        # collection may gain the record after its last fetch.
        title_form = TitleForm.AS_GIVEN
        min_confidence = identify_config.min_confidence_in_collection
    else:
        title_form = readings.likeliest.title_form
        min_confidence = min_confidence_for(readings.likeliest, identify_config)
    confidence = _confidence_below(identification, min_confidence)
    if confidence is None:
        return True
    journal.write(
        entries.IdentifyBelowMinConfidence(
            artist=identification.artist,
            title=identification.title,
            confidence=confidence,
            min_confidence=min_confidence,
            in_collection=readings is not None,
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
    bar = min_credit_agreement(corroborated=corroborated)
    if reading.artist_similarity >= bar:
        return True
    credited = reading.release.credit(reading.track)
    if names_their_work(reading):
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
