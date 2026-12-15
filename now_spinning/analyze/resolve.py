from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TypeAlias

from ..collection.collection import Collection, Query, Readings
from ..collection.release import TrackRef
from ..config import IdentifyConfig
from ..identify.identification import Identification
from ..thread import to_thread
from .bars import clears, credit_agrees, min_confidence_for

Resolver: TypeAlias = Callable[
    [Sequence[Identification], TrackRef | None], Awaitable["Resolution | None"]
]


def resolver_over(
    collection: Collection,
    min_title_similarity: float,
    identify_config: IdentifyConfig,
) -> Resolver:
    async def resolve(
        identifications: Sequence[Identification], preferred_track_ref: TrackRef | None
    ) -> Resolution | None:
        return await to_thread(
            best_resolution,
            collection,
            identifications,
            min_title_similarity,
            identify_config,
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
    identify_config: IdentifyConfig,
    preferred_track_ref: TrackRef | None,
) -> Resolution | None:
    """The resolution likeliest to be what played, or None where nothing named is
    in the collection.

    A confident first identification is also resolved to None where every
    resolution is too weak to stand, so that the record it names is the one not
    in the collection.
    """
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
    standing = [
        resolution
        for resolution in resolutions
        if _could_stand(resolution, identify_config, preferred_track_ref)
    ]
    if not standing and clears(identifications[0], identify_config.min_confidence):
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

    return max(standing or resolutions, key=rank, default=None)


def _could_stand(
    resolution: Resolution,
    identify_config: IdentifyConfig,
    preferred_track_ref: TrackRef | None,
) -> bool:
    """Whether acceptance could admit it at some place of the playhead."""
    identification, reading = resolution.identification, resolution.readings.likeliest
    if clears(identification, identify_config.min_confidence):
        return True
    on_playing_release = (
        preferred_track_ref is not None
        and reading.release.discogs_id == preferred_track_ref.release_id
    )
    return clears(
        identification, min_confidence_for(reading, identify_config)
    ) and credit_agrees(reading, corroborated=on_playing_release)


def _query(identification: Identification) -> Query:
    return Query(
        artist=identification.artist,
        title=identification.title,
        duration_ms=identification.duration_ms,
    )
