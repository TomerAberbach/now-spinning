"""Where identification meets the collection.

The one place the two are composed: the schedule knows nothing about a
collection, and the collection knows nothing about being asked from a
thread. Kept beside the layers rather than in either, because the deciding
in ``album`` never reaches it — it is handed the resolver already built.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..collection.collection import Collection, Matches
from ..collection.release import TrackRef
from ..config import Config
from ..identify.identification import Identification
from ..identify.scheduler import Resolution, Resolve
from ..thread import to_thread


def collection_resolver(
    collection: Collection, config: Config
) -> Resolve[TrackRef, Matches]:
    """How the identify task turns a fingerprint into a release and a track.

    Runs inside that task rather than on the loop, because the fuzzy match is
    slow enough to cost a session an inter-track gap. So an ambiguous
    fingerprint (a title-variant tie) defers to where local tracking put the
    needle when the clip was taken, not to where the playhead has since got
    to. The threshold is read per call, not bound here, so a configuration
    changed after the wiring still takes effect.

    This is where identification meets the collection, and the only place the
    two are composed: the schedule below knows nothing about a collection, and
    the collection knows nothing about being asked from a thread.
    """

    async def resolve(
        idents: Sequence[Identification], prefer: TrackRef | None
    ) -> Resolution[Matches] | None:
        return await to_thread(
            _best_resolution,
            collection,
            idents,
            config.discogs.min_match_ratio,
            prefer,
        )

    return resolve


def _best_resolution(
    collection: Collection,
    idents: Sequence[Identification],
    threshold: float,
    prefer: TrackRef | None,
) -> Resolution[Matches] | None:
    """The candidate that best matches a release on the shelf.

    Ranked by how well it matches, then by how well its credit agrees with
    the release matched, then by whether it lands where local tracking
    expects, then by the identifier's own confidence. Matching first is what
    lets a record that is owned outrank a better-fingerprinted recording of
    the same music that is not: the identifier scores audio against
    everything ever pressed, while a candidate naming a track of a release
    on the shelf is the far stronger claim about what is on the platter.
    Credit and tracking come next because two candidates can each match a
    different record exactly, as when two records share a title spelled two
    ways, and the identifier's order between them says nothing about which
    is on the platter. Confidence still separates candidates that match the
    same release, where it distinguishes two edits of one track and so
    decides where the needle is within it.

    One thread hop for every candidate together, because this runs inside
    the identify task and each match is a pass over the whole collection.
    """
    resolutions = [
        Resolution(identification=ident, resolved=matches)
        for ident in idents
        if (matches := collection.match(ident, threshold, prefer=prefer))
    ]
    if not resolutions:
        return None

    def rank(resolution: Resolution[Matches]) -> tuple[float, float, bool, float]:
        match = resolution.resolved[0]
        return (
            match.similarity,
            match.artist_similarity,
            match.release.ref(match.track) == prefer,
            resolution.identification.confidence or 0.0,
        )

    return max(resolutions, key=rank)
