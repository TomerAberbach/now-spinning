from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Reading, Readings
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..journal import entries
from .identify_scheduler import Identified
from .playhead import NowPlaying, reachable_from


@dataclass(frozen=True)
class Accepted:
    readings: Readings
    ident: Identification


@dataclass(frozen=True)
class NotInCollection: ...


@dataclass(frozen=True)
class Rejected:
    """The reason is already journaled."""


Acceptance = Accepted | NotInCollection | Rejected


def accept(
    answer: Identified,
    *,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Acceptance:
    ident, readings = answer.ident, answer.readings
    if not _meets_min_confidence(ident, readings, config):
        return Rejected()
    if readings is None:
        journal.write(
            entries.IdentifyNoCollectionMatch(
                artist=ident.artist, title=ident.title, confidence=ident.confidence
            )
        )
        return NotInCollection()
    if not _credit_agrees(ident, readings, config, playhead):
        return Rejected()
    allowed = _allowed_by_playhead(ident, readings, config, playhead)
    if allowed is None:
        return Rejected()
    return Accepted(readings=allowed, ident=ident)


def _meets_min_confidence(
    ident: Identification, readings: Readings | None, config: IdentifyConfig
) -> bool:
    in_collection = readings is not None
    # Dropping the qualifier lets a truncated tracklist match, but it also
    # matches any recording whose title ends in one against the plain title,
    # so owning the record buys such a match nothing.
    dropped_qualifier = readings is not None and readings.likeliest.dropped_qualifier
    min_confidence = (
        config.min_confidence
        if dropped_qualifier or not in_collection
        else config.min_confidence_in_collection
    )
    confidence = _confidence_below(ident, min_confidence)
    if confidence is None:
        return True
    journal.write(
        entries.IdentifyBelowMinConfidence(
            artist=ident.artist,
            title=ident.title,
            confidence=confidence,
            min_confidence=min_confidence,
            in_collection=in_collection,
            dropped_qualifier=dropped_qualifier,
        )
    )
    return False


def _confidence_below(ident: Identification, bar: float) -> float | None:
    if ident.confidence is None or ident.confidence >= bar:
        return None
    return ident.confidence


# Measured over real sessions: every genuine credit scores 1.0 once
# normalized, the worst wrong one 0.42, and a genuine credit in a different
# word order 0.49. Where the playhead also checks the match, the bar sits in
# the gap. Where the credit is the whole check, it rises past the reordered
# credit too, because rejecting a right answer costs the attempt.
_MIN_CREDIT_AGREEMENT = 0.6
_UNCORROBORATED_CREDIT_AGREEMENT = 0.8


def _credit_agrees(
    ident: Identification,
    readings: Readings,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> bool:
    confidence = _confidence_below(ident, config.min_confidence)
    if confidence is None:
        return True
    match = readings.likeliest
    bar = (
        _MIN_CREDIT_AGREEMENT
        if _constrains(match, playhead)
        else _UNCORROBORATED_CREDIT_AGREEMENT
    )
    if match.artist_similarity >= bar:
        return True
    credited = match.track.artists or (match.release.artist,)
    journal.write(
        entries.IdentifyRejectedCredit(
            confidence=confidence,
            identified=ident.artist,
            credited=", ".join(credited),
            agreement=round(match.artist_similarity, 2),
            required=bar,
        )
    )
    return False


def _allowed_by_playhead(
    ident: Identification,
    readings: Readings,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Readings | None:
    confidence = _confidence_below(ident, config.min_confidence)
    if confidence is None:
        return readings
    if not _reachable_from_playhead(readings.likeliest, playhead):
        journal.write(
            entries.IdentifyRejectedUnreachable(
                confidence=confidence,
                matched=readings.likeliest.track.position,
                playhead=playhead.track.position if playhead else "",
            )
        )
        return None
    journal.write(
        entries.IdentifyAcceptedLowConfidence(
            confidence=confidence, position=readings.likeliest.track.position
        )
    )
    return readings


def _reachable_from_playhead(match: Reading, playhead: NowPlaying | None) -> bool:
    if playhead is None or not _constrains(match, playhead):
        return True
    return reachable_from(match, playhead)


def _constrains(match: Reading, playhead: NowPlaying | None) -> bool:
    return (
        playhead is not None and match.release.discogs_id == playhead.release.discogs_id
    )
