"""Whether an identification is good enough to act on.

An answer from the identifier is a claim: a fingerprint comes with a
confidence, and the release it names may be one the collection lacks. What is
here weighs that claim against the confidence bars and against where local
tracking says the needle could plausibly be, and says which of three things the
answer is. It holds no state and reads no clock, so a verdict depends on nothing
but the answer, the configuration and the playhead it was handed.

Rejection is journaled here, beside the reasoning that produced it, so a
caller acts on the verdict alone.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Match, Readings
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..journal import entries
from .playhead import NowPlaying, reachable_from
from .scheduler import Recognized


@dataclass(frozen=True)
class Accepted:
    """The answer stands: seed the playhead from these readings.

    ``captured_at`` is not repeated here, because the answer always contains
    one.
    """

    readings: Readings
    ident: Identification


@dataclass(frozen=True)
class NotInCollection:
    """A confident fingerprint for a record no release matched.

    Which is what a record bought since startup looks like, so the caller is
    expected to hold it rather than drop it.
    """


@dataclass(frozen=True)
class Rejected:
    """The answer does not stand. The reason is already journaled."""


Verdict = Accepted | NotInCollection | Rejected


def verdict_for(
    answer: Recognized,
    *,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Verdict:
    """What an identification amounts to, given where the needle is."""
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
    """Whether the identification is confident enough to act on.

    Owning the record is a strong prior: an identification that also matches
    the collection clears a lower confidence bar. Not where the match needed
    the identification's trailing qualifier thrown away, though. Dropping it
    is what lets a tracklist that omits or truncates a qualifier still match,
    and it also turns any recording whose title *ends* in one into a match
    for the plain title: a live Doors track matched a record's "Money" at
    the in-collection floor, on a title the identification had not claimed.
    A match resting on that must clear the full bar on its own.
    """
    in_collection = readings is not None
    # A match made only by throwing the identification's qualifier away is
    # held to the full bar even though the release is on the shelf.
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
    """The identification's confidence where it falls short of ``bar``.

    ``None`` where it clears the bar. An identifier that reports no
    confidence is taken at its word.
    """
    if ident.confidence is None or ident.confidence >= bar:
        return None
    return ident.confidence


# How closely the credits must agree for a match riding the in-collection
# floor. Every genuine credit measured across real sessions scores 1.0, and
# the worst wrong one 0.42, so the bar sits in the gap rather than near
# either side of it.
_MIN_CREDIT_AGREEMENT = 0.6
# What it takes where the playhead constrains nothing, which is every side's
# first identification. The credit is then the whole of the check, so the bar
# rises, but not to the 1.0 that whole-word containment scores: a credit
# written in a different word order reaches 0.49, and rejecting a correct
# answer costs the attempt and can leave the side unidentified. Measured
# across real credits, the wrong ones reach 0.42 and the genuine variants
# ("Simon & Garfunkel" against "Simon and Garfunkel", "Beyoncé" against
# "Beyonce") 1.0 once normalized, so the bar sits between them and does not
# rest on that normalization being complete.
_UNCORROBORATED_CREDIT_AGREEMENT = 0.8


def _credit_agrees(
    ident: Identification,
    readings: Readings,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> bool:
    """Whether a weak match is corroborated by who the track is credited to.

    Owning the record is what lets a match below the full bar through, so the
    record has to be the one the identification named. Discogs credits a
    track to its own performers wherever the release credit would mislead, so
    this can be asked of a soundtrack as much as of an album. A match
    clearing the full bar is not asked: a confident fingerprint outweighs a
    credit either catalogue may have entered differently.

    How well they must agree depends on what else is checking the match. A
    playhead on the same record holds it to the track beside the needle, and a
    credit that agrees well corroborates it. With no playhead there is
    no second check, so the credits must contain one another.
    """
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
    """The readings let through on the collection's strength, if any.

    An identification clearing the full confidence bar is unconstrained. A
    weak acceptance, one clearing only the in-collection bar, must name a
    track the needle could have reached. Judged on the likeliest match, and
    the whole answer stands or falls with it: keeping a lower-ranked sibling
    because it is beside the playhead would let a weak fingerprint through on
    a coincidence of position. Where it stands, the ties are kept with it,
    and the playhead drops the ones its own readings cannot reach.
    """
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


def _reachable_from_playhead(match: Match, playhead: NowPlaying | None) -> bool:
    """Whether a match names a track the needle could have reached.

    Owning the record buys a weak acceptance its lower confidence bar, but a
    weak identification still picks the wrong track of the right release easily,
    most of all on a record that works one composer's themes over and over,
    where every track shares material. Local tracking has the needle either
    still on its track or just crossed into the next one, so a weakly accepted
    match claiming anywhere else is dropped, and the playhead stands.

    Only a weak acceptance is held to this: a confident identification is allowed to
    indicate the needle moved somewhere unexpected, which is what a lift and
    re-drop mid-side looks like. Nothing is tracked after a side ends (the
    playhead resets at idle), so the next side starts unconstrained.
    """
    if playhead is None or not _constrains(match, playhead):
        return True
    return reachable_from(match, playhead)


def _constrains(match: Match, playhead: NowPlaying | None) -> bool:
    """Whether the playhead says anything about where this match can fall.

    Only a playhead on the record the match names does. Nothing is tracked
    after a side ends, and a different record going on is a move the playhead
    it replaces cannot speak to.
    """
    return (
        playhead is not None and match.release.discogs_id == playhead.release.discogs_id
    )
