from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from ..collection.places import Place
from ..collection.release import PRESSED_BY, RECORDED_AT, Company, Release


class Stage(StrEnum):
    """A step in making a record that happens somewhere, in the order a record
    goes through them."""

    RECORDED = "recorded"
    MIXED = "mixed"
    MASTERED = "mastered"
    CUT = "cut"
    PLATED = "plated"
    PRESSED = "pressed"
    PRINTED = "printed"


@dataclass(frozen=True)
class Origin:
    """A company a record credits with stages of its making, and where it is."""

    company: str
    stages: tuple[Stage, ...]
    place: Place


def origins_of(release: Release, places: Mapping[int, Place]) -> tuple[Origin, ...]:
    """One origin a company, with every stage the record credits it with, in the
    order of their first stage. A company with no place is left out."""
    made: dict[int, tuple[str, set[Stage]]] = {}
    for company in making_companies(release):
        if company.discogs_id in places:
            _, stages = made.setdefault(company.discogs_id, (company.name, set()))
            stages.add(_STAGE_ROLES[company.role])
    rank = {stage: at for at, stage in enumerate(Stage)}
    return tuple(
        sorted(
            (
                Origin(
                    company=name,
                    stages=tuple(sorted(stages, key=rank.__getitem__)),
                    place=places[company_id],
                )
                for company_id, (name, stages) in made.items()
            ),
            key=lambda origin: rank[origin.stages[0]],
        )
    )


def making_companies(release: Release) -> list[Company]:
    return [company for company in release.companies if company.role in _STAGE_ROLES]


_STAGE_ROLES = {
    RECORDED_AT: Stage.RECORDED,
    "Overdubbed At": Stage.RECORDED,
    "Mixed At": Stage.MIXED,
    "Edited At": Stage.MIXED,
    "Mastered At": Stage.MASTERED,
    "Remastered At": Stage.MASTERED,
    "Lacquer Cut At": Stage.CUT,
    "Plated At": Stage.PLATED,
    PRESSED_BY: Stage.PRESSED,
    "Printed By": Stage.PRINTED,
}
"""The roles Discogs credits a company with that name where a stage happened. The
rest, a copyright or a distributor, name an office."""
