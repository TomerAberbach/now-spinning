"""Whether an identification is good enough to act on.

An answer from the identifier is a claim, not a fact: a fingerprint carries a
confidence, and the release it names may be one the collection doesn't have. What
is here weighs that claim against two things — the confidence bars, and where local
tracking says the needle could plausibly be — and says which of three things
the answer is. It holds no state and reads no clock, so a verdict depends on
nothing but the answer, the configuration and the playhead it was handed.

Rejection is journaled here, beside the reasoning that produced it, so a
caller acts on the verdict alone.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..collection.collection import Match, Matches
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..identify.scheduler import IdentifyAnswer
from ..journal import entries
from .playhead import NowPlaying


@dataclass(frozen=True)
class Accepted:
    """The answer stands: seed the playhead from this match.

    ``matches`` is every release/track the answer could still be, likeliest
    first: an accepted verdict is what establishes it is not empty. More than
    one means the collection cannot tell them apart, and what plays next is
    what will. ``captured_at`` is not repeated here, because the answer
    always carries one.
    """

    matches: Matches
    ident: Identification


@dataclass(frozen=True)
class NotInCollection:
    """A confident fingerprint for a record no release matched.

    Which is what a record bought since startup looks like, so the caller is
    expected to hold it rather than drop it.

    Every candidate the identifier named, because a collection that grows
    into the record may match one it ranked below the first.
    """

    candidates: tuple[Identification, ...]


@dataclass(frozen=True)
class Rejected:
    """The answer does not stand. The reason is already journaled."""


Verdict = Accepted | NotInCollection | Rejected


def verdict_for(
    answer: IdentifyAnswer[Matches],
    *,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Verdict:
    """What an identification amounts to, given where the needle is."""
    ident, matches = answer.ident, answer.resolved or ()
    if ident is None:
        journal.write(entries.IdentifyNoMatch(attempt=answer.attempt + 1))
        return Rejected()
    if not _meets_min_confidence(ident, matches, config):
        return Rejected()
    if not matches:
        journal.write(
            entries.IdentifyNoCollectionMatch(
                artist=ident.artist, title=ident.title, confidence=ident.confidence
            )
        )
        return NotInCollection(candidates=answer.candidates)
    if not _credit_agrees(ident, matches, config, playhead):
        return Rejected()
    allowed = _allowed_by_playhead(ident, matches, config, playhead)
    if not allowed:
        return Rejected()
    return Accepted(matches=allowed, ident=ident)


def _meets_min_confidence(
    ident: Identification, matches: Matches, config: IdentifyConfig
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
    in_collection = bool(matches)
    # A match made only by throwing the identification's qualifier away is
    # held to the full bar even though the release is on the shelf.
    dropped_qualifier = in_collection and matches[0].dropped_qualifier
    min_confidence = (
        config.min_confidence
        if dropped_qualifier or not in_collection
        else config.min_confidence_in_collection
    )
    if ident.confidence is None or ident.confidence >= min_confidence:
        return True
    journal.write(
        entries.IdentifyBelowMinConfidence(
            artist=ident.artist,
            title=ident.title,
            confidence=ident.confidence,
            min_confidence=min_confidence,
            in_collection=in_collection,
            dropped_qualifier=dropped_qualifier,
        )
    )
    return False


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
    matches: Matches,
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
    if ident.confidence is None or ident.confidence >= config.min_confidence:
        return True
    bar = (
        _MIN_CREDIT_AGREEMENT
        if _constrains(matches[0], playhead)
        else _UNCORROBORATED_CREDIT_AGREEMENT
    )
    if matches[0].artist_similarity >= bar:
        return True
    credited = matches[0].track.artists or (matches[0].release.artist,)
    journal.write(
        entries.IdentifyRejectedCredit(
            confidence=ident.confidence,
            identified=ident.artist,
            credited=", ".join(credited),
            agreement=round(matches[0].artist_similarity, 2),
            required=bar,
        )
    )
    return False


def _allowed_by_playhead(
    ident: Identification,
    matches: Matches,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Matches:
    """The matches let through on the collection's strength, if any.

    An identification clearing the full confidence bar is unconstrained; a weak
    acceptance — one clearing only the in-collection bar — must land where the
    needle could have got to. Judged on the likeliest match, and the whole
    answer stands or falls with it: keeping a lower-ranked sibling because it
    happens to sit beside the playhead would let a weak fingerprint through on
    a coincidence of position. Where it stands, the ties travel with it, and
    the playhead drops the ones its own readings cannot reach.
    """
    if ident.confidence is None or ident.confidence >= config.min_confidence:
        return matches
    if not _reachable_from_playhead(matches[0], playhead):
        journal.write(
            entries.IdentifyRejectedUnreachable(
                confidence=ident.confidence,
                matched=matches[0].track.position,
                playhead=playhead.track.position if playhead else "",
            )
        )
        return ()
    journal.write(
        entries.IdentifyAcceptedLowConfidence(
            confidence=ident.confidence, position=matches[0].track.position
        )
    )
    return matches


def _reachable_from_playhead(match: Match, playhead: NowPlaying | None) -> bool:
    """Whether a match lands where the needle could have got to.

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
    return 0 <= match.track.index - playhead.track.index <= 1


def _constrains(match: Match, playhead: NowPlaying | None) -> bool:
    """Whether the playhead says anything about where this match can land.

    Only a playhead on the record the match names does. Nothing is tracked
    after a side ends, and a different record going on is a move the playhead
    it replaces cannot speak to.
    """
    return (
        playhead is not None and match.release.discogs_id == playhead.release.discogs_id
    )
