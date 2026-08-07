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
from ..collection.collection import Match
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..identify.scheduler import IdentifyAnswer
from ..journal import entries
from .playhead import NowPlaying


@dataclass(frozen=True)
class Accepted:
    """The answer stands: seed the playhead from this match.

    Both fields are the answer's own, narrowed: an accepted verdict is what
    establishes that neither is None. ``captured_at`` is not repeated here,
    because the answer always carries one.
    """

    match: Match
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
    answer: IdentifyAnswer[Match],
    *,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> Verdict:
    """What an identification amounts to, given where the needle is."""
    ident, match = answer.ident, answer.resolved
    if ident is None:
        journal.write(entries.IdentifyNoMatch(attempt=answer.attempt + 1))
        return Rejected()
    if not _meets_min_confidence(ident, match, config):
        return Rejected()
    if match is None:
        journal.write(
            entries.IdentifyNoCollectionMatch(
                artist=ident.artist, title=ident.title, confidence=ident.confidence
            )
        )
        return NotInCollection(candidates=answer.candidates)
    if not _allowed_by_playhead(ident, match, config, playhead):
        return Rejected()
    return Accepted(match=match, ident=ident)


def _meets_min_confidence(
    ident: Identification, match: Match | None, config: IdentifyConfig
) -> bool:
    """Whether the identification is confident enough to act on.

    Owning the record is a strong prior: an identification that also matches
    the collection clears a lower confidence bar.
    """
    min_confidence = (
        config.min_confidence_in_collection
        if match is not None
        else config.min_confidence
    )
    if ident.confidence is None or ident.confidence >= min_confidence:
        return True
    journal.write(
        entries.IdentifyBelowMinConfidence(
            artist=ident.artist,
            title=ident.title,
            confidence=ident.confidence,
            min_confidence=min_confidence,
            in_collection=match is not None,
        )
    )
    return False


def _allowed_by_playhead(
    ident: Identification,
    match: Match,
    config: IdentifyConfig,
    playhead: NowPlaying | None,
) -> bool:
    """Whether a match let through on the collection's strength may land.

    An identification clearing the full confidence bar is unconstrained; a weak
    acceptance — one clearing only the in-collection bar — must land where the
    needle could have got to.
    """
    if ident.confidence is None or ident.confidence >= config.min_confidence:
        return True
    if not _reachable_from_playhead(match, playhead):
        journal.write(
            entries.IdentifyRejectedUnreachable(
                confidence=ident.confidence,
                matched=match.track.position,
                playhead=playhead.track.position if playhead else "",
            )
        )
        return False
    journal.write(
        entries.IdentifyAcceptedLowConfidence(
            confidence=ident.confidence, position=match.track.position
        )
    )
    return True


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
    if playhead is None:
        return True
    if match.release.discogs_id != playhead.release.discogs_id:
        # A different record went on, so the playhead constrains nothing.
        return True
    return 0 <= match.track.index - playhead.track.index <= 1
