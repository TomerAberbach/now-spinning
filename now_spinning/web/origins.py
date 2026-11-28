from __future__ import annotations

from pydantic import BaseModel

from ..collection.places import Place, PlaceCache, place_cache_path
from ..collection.release import Release
from ..config import Config
from ..stats.origins import Stage, making_companies, origins_of


class OriginAnswer(BaseModel):
    company: str
    stages: tuple[Stage, ...]
    place: Place


def place_cache(config: Config) -> PlaceCache:
    return PlaceCache(place_cache_path(config.cache_dir))


def home_of(config: Config) -> Place | None:
    home = config.home.location
    return None if home is None else Place(*home)


def origins_known(release: Release, places: PlaceCache) -> tuple[OriginAnswer, ...]:
    known = places.placed(company.discogs_id for company in making_companies(release))
    return tuple(
        OriginAnswer(company=one.company, stages=one.stages, place=one.place)
        for one in origins_of(release, known)
    )
