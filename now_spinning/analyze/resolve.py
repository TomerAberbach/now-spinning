from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from ..collection.collection import Collection, Query, Readings
from ..collection.release import TrackRef
from ..identify.identification import Identification
from ..thread import to_thread

Resolver: TypeAlias = Callable[
    [Sequence[Identification], TrackRef | None], Awaitable["Resolution | None"]
]


def resolver_over(collection: Collection, min_title_similarity: float) -> Resolver:
    async def resolve(
        identifications: Sequence[Identification], preferred_track_ref: TrackRef | None
    ) -> Resolution | None:
        return await to_thread(
            best_resolution,
            collection,
            identifications,
            min_title_similarity,
            preferred_track_ref,
        )

    return resolve


@dataclass(frozen=True)
class Resolution:
    identification: Identification
    readings: Readings


def best_resolution(
    collection: Collection,
    identifications: Sequence[Identification],
    min_title_similarity: float,
    preferred_track_ref: TrackRef | None,
) -> Resolution | None:
    found = (
        (
            identification,
            Readings.of(
                collection.find(
                    _query(identification),
                    min_title_similarity,
                    preferred_track_ref=preferred_track_ref,
                )
            ),
        )
        for identification in identifications
    )
    resolutions = [
        Resolution(identification=identification, readings=readings)
        for identification, readings in found
        if readings is not None
    ]
    if not resolutions:
        return None

    def rank(resolution: Resolution) -> tuple[float, bool, float, bool, float]:
        # An identification naming the track outranks one naming a medley it
        # is part of: the medley is a longer performance, and its length would
        # be seeded as the track's.
        reading = resolution.readings.likeliest
        return (
            reading.title_similarity,
            reading.medley_part is None,
            reading.artist_similarity,
            reading.release.track_ref(reading.track) == preferred_track_ref,
            resolution.identification.confidence or 0.0,
        )

    return max(resolutions, key=rank)


def _query(identification: Identification) -> Query:
    return Query(
        artist=identification.artist,
        title=identification.title,
        duration_ms=identification.duration_ms,
    )
