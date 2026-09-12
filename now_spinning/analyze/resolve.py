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
    identification: Identification
    readings: Readings


Resolve: TypeAlias = Callable[
    [Sequence[Identification], TrackRef | None], Awaitable["Resolution | None"]
]


def collection_resolver(collection: Collection, min_match_ratio: float) -> Resolve:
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
    return Query(artist=ident.artist, title=ident.title, duration_ms=ident.duration_ms)
