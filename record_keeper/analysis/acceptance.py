"""Whether an identification is good enough to act on.

An answer from the identifier is a claim, not a fact: a fingerprint carries a
score, and the release it names may be one the collection doesn't have. What
is here weighs that claim against two things — the score bars, and where local
tracking says the needle could plausibly be — and says which of three things
the answer is. It holds no state and reads no clock, so a verdict depends on
nothing but the answer, the configuration and the playhead it was handed.

Rejection is journaled here, beside the reasoning that produced it, so a
caller acts on the verdict alone.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import journal
from ..catalog.collection import Match
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..identify.scheduler import Answer
from ..journal import records
from .tracker import NowPlaying


@dataclass(frozen=True)
class Accepted:
    """The answer stands: seed the tracker from this match.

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
    """

    ident: Identification


@dataclass(frozen=True)
class Rejected:
    """The answer does not stand. The reason is already journaled."""


Verdict = Accepted | NotInCollection | Rejected


def verdict_for(
    answer: Answer[Match], *, config: IdentifyConfig, playhead: NowPlaying | None
) -> Verdict:
    """What an identification amounts to, given where the needle is."""
    ident, match = answer.ident, answer.resolved
    if ident is None:
        journal.write(records.IdentifyNoMatch(attempt=answer.attempt + 1))
        return Rejected()
    if not _meets_min_score(ident, match, config):
        return Rejected()
    if match is None:
        journal.write(
            records.IdentifyNoCollectionMatch(
                artist=ident.artist, title=ident.title, score=ident.score
            )
        )
        return NotInCollection(ident=ident)
    if not _allowed_by_playhead(ident, match, config, playhead):
        return Rejected()
    return Accepted(match=match, ident=ident)


def _meets_min_score(
    ident: Identification, match: Match | None, config: IdentifyConfig
) -> bool:
    """Whether the fingerprint scores high enough to act on.

    Owning the record is a strong prior: a weak fingerprint that also matches
    the collection clears a lower score bar.
    """
    min_score = (
        config.min_score_in_collection if match is not None else config.min_score
    )
    if ident.score is None or ident.score >= min_score:
        return True
    journal.write(
        records.IdentifyBelowMinScore(
            artist=ident.artist,
            title=ident.title,
            score=ident.score,
            min_score=min_score,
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

    A fingerprint clearing the full score bar is unconstrained; one that only
    cleared the in-collection bar must land where the needle could have got to.
    """
    if ident.score is None or ident.score >= config.min_score:
        return True
    if not _reachable_from_playhead(match, playhead):
        journal.write(
            records.IdentifyRejectedUnreachable(
                score=ident.score,
                matched=match.track.position,
                playhead=playhead.track.position if playhead else "",
            )
        )
        return False
    journal.write(
        records.IdentifyAcceptedLowScore(
            score=ident.score, position=match.track.position
        )
    )
    return True


def _reachable_from_playhead(match: Match, playhead: NowPlaying | None) -> bool:
    """Whether a match lands where the needle could have got to.

    Owning the record buys a weak fingerprint a lower score bar, but a weak
    fingerprint still picks the wrong track of the right release easily, most
    of all on a record that works one composer's themes over and over, where
    every track shares material. Local tracking has the needle either still on
    its track or just crossed into the next one, so a weak match claiming
    anywhere else is dropped, and the playhead stands.

    Only a weak match is held to this: a confident fingerprint is allowed to
    indicate the needle moved somewhere unexpected, which is what a lift and
    re-drop mid-side looks like. Nothing is tracked after a side ends (the
    tracker resets at idle), so the next side starts unconstrained.
    """
    if playhead is None:
        return True
    if match.release.discogs_id != playhead.release.discogs_id:
        # A different record went on, so the playhead constrains nothing.
        return True
    return 0 <= match.track.index - playhead.track.index <= 1
