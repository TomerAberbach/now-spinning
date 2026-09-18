from __future__ import annotations

from ..collection.release import Company, Release
from .fact import FactContext, FactGroup, FactShape, possessive

PRESSED_BY = "Pressed By"
RECORDED_AT = "Recorded At"
PLACED_ROLES = (PRESSED_BY, RECORDED_AT)


def _one(release: Release, role: str) -> Company | None:
    companies = release.made_by(role)
    return companies[0] if len(companies) == 1 else None


def recorded_then_pressed(context: FactContext) -> str | None:
    release = context.release
    if release.original_year is None or release.year is None:
        return None
    return f"Recorded in {release.original_year}, pressed in {release.year}"


def plant_distance(context: FactContext) -> str | None:
    plant_company = _one(context.release, PRESSED_BY)
    if plant_company is None:
        return None
    miles = context.miles_to(plant_company)
    if miles is None:
        return None
    return f"Pressed at {plant_company.name}, {miles} miles from here"


def studio_distance(context: FactContext) -> str | None:
    studio_company = _one(context.release, RECORDED_AT)
    if studio_company is None:
        return None
    miles = context.miles_to(studio_company)
    if miles is None:
        return None
    return f"Recorded at {studio_company.name}, {miles} miles from here"


def plant(context: FactContext) -> str | None:
    plant_company = _one(context.release, PRESSED_BY)
    return None if plant_company is None else f"Pressed at {plant_company.name}"


def studio(context: FactContext) -> str | None:
    studio_company = _one(context.release, RECORDED_AT)
    return None if studio_company is None else f"Recorded at {studio_company.name}"


def _shared(
    context: FactContext, role: str, phrase: str, suffix: str = ""
) -> str | None:
    for company in context.release.made_by(role):
        others = [
            release
            for release in context.others
            if any(
                other_company.discogs_id == company.discogs_id
                for other_company in release.made_by(role)
            )
        ]
        if len(others) == 1:
            other_release = others[0]
            return (
                f'{phrase} {possessive(other_release.artist)} "{other_release.title}"'
                f"{suffix}"
            )
    return None


def same_plant(context: FactContext) -> str | None:
    return _shared(context, PRESSED_BY, "Pressed at the same plant as")


def same_studio(context: FactContext) -> str | None:
    return _shared(context, RECORDED_AT, "Recorded where", suffix=" was")


SHAPES = (
    FactShape(
        "recorded_then_pressed",
        FactGroup.RECORD,
        rarity=0.51,
        find=recorded_then_pressed,
    ),
    FactShape("plant_distance", FactGroup.RECORD, rarity=0.8, find=plant_distance),
    FactShape("studio_distance", FactGroup.RECORD, rarity=0.95, find=studio_distance),
    FactShape("plant", FactGroup.RECORD, rarity=0.56, find=plant),
    FactShape("studio", FactGroup.RECORD, rarity=0.91, find=studio),
    FactShape("same_plant", FactGroup.RECORD, rarity=0.79, find=same_plant),
    FactShape("same_studio", FactGroup.RECORD, rarity=0.93, find=same_studio),
)
