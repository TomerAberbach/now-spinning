"""Where identification meets the collection.

The one place the two are composed: the schedule holds what a lookup produced
without reading it, and the collection knows nothing about being asked from a
thread. Kept beside the layers rather than in either, because the deciding in
``album`` never reaches it. It is handed the resolver already built.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from ..collection.collection import Collection, Query, Readings
from ..collection.release import TrackRef
from ..identify.identification import Identification
from ..thread import to_thread


@dataclass(frozen=True)
class Resolution:
    """What a lookup made of a clip's candidates, and which one it took.

    The identifier ranks candidates on the audio, and the lookup may take
    one it ranked lower. Everything the answer is anchored by (the play
    offset, the duration, the confidence) is the taken candidate's, so it is
    kept beside what the lookup produced rather than re-derived from the
    ranking.
    """

    identification: Identification
    readings: Readings


Resolve: TypeAlias = Callable[
    [Sequence[Identification], TrackRef | None], Awaitable["Resolution | None"]
]


def collection_resolver(collection: Collection, min_match_ratio: float) -> Resolve:
    """How the identify task turns a fingerprint into a release and a track.

    Runs inside that task rather than on the loop, because the fuzzy match is
    slow enough to cost a session an inter-track gap. So an ambiguous
    fingerprint (a title-variant tie) defers to where local tracking put the
    needle when the clip was taken, not to where the playhead has since got
    to. ``min_match_ratio`` is the bar a title has to clear.
    """

    async def resolve(
        idents: Sequence[Identification], prefer: TrackRef | None
    ) -> Resolution | None:
        return await to_thread(
            best_resolution,
            collection,
            idents,
            min_match_ratio,
            prefer,
        )

    return resolve


def best_resolution(
    collection: Collection,
    idents: Sequence[Identification],
    min_match_ratio: float,
    prefer: TrackRef | None,
) -> Resolution | None:
    """The candidate that best matches a release on the shelf.

    Ranked by how well it matches, then by how well its credit agrees with
    the release matched, then by whether it falls where local tracking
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
    found = (
        (
            ident,
            Readings.of(
                collection.match(_query(ident), min_match_ratio, prefer=prefer)
            ),
        )
        for ident in idents
    )
    resolutions = [
        Resolution(identification=ident, readings=readings)
        for ident, readings in found
        if readings is not None
    ]
    if not resolutions:
        return None

    def rank(resolution: Resolution) -> tuple[float, float, bool, float]:
        match = resolution.readings.likeliest
        return (
            match.similarity,
            match.artist_similarity,
            match.release.ref(match.track) == prefer,
            resolution.identification.confidence or 0.0,
        )

    return max(resolutions, key=rank)


def _query(ident: Identification) -> Query:
    """What of an identification the shelf is asked about."""
    return Query(artist=ident.artist, title=ident.title, duration_ms=ident.duration_ms)
