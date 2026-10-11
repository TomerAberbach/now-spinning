from __future__ import annotations

from ..collection.release import Company, Release
from .fact import FactContext, FactGroup, FactShape, named

PRESSED_BY = "Pressed By"
RECORDED_AT = "Recorded At"
PLACED_ROLES = (PRESSED_BY, RECORDED_AT)


def released_then_pressed(context: FactContext) -> str | None:
    release = context.release
    if release.original_year is None or release.year is None:
        return None
    if release.original_year == release.year:
        return None
    return f"First released in {release.original_year}, pressed in {release.year}"


def plant_distance(context: FactContext) -> str | None:
    return _distance(context, PRESSED_BY, "Pressed at")


def studio_distance(context: FactContext) -> str | None:
    return _distance(context, RECORDED_AT, "Recorded at")


def plant(context: FactContext) -> str | None:
    return _made_at(context, PRESSED_BY, "Pressed at")


def studio(context: FactContext) -> str | None:
    return _made_at(context, RECORDED_AT, "Recorded at")


def same_plant(context: FactContext) -> str | None:
    return _shared(context, PRESSED_BY, "Pressed at the same plant as")


def same_studio(context: FactContext) -> str | None:
    return _shared(context, RECORDED_AT, "Recorded where", suffix=" was")


SHAPES = (
    FactShape(
        "released_then_pressed",
        FactGroup.RECORD,
        rarity=0.51,
        find=released_then_pressed,
    ),
    FactShape("plant_distance", FactGroup.RECORD, rarity=0.8, find=plant_distance),
    FactShape("studio_distance", FactGroup.RECORD, rarity=0.95, find=studio_distance),
    FactShape("plant", FactGroup.RECORD, rarity=0.56, find=plant),
    FactShape("studio", FactGroup.RECORD, rarity=0.91, find=studio),
    FactShape("same_plant", FactGroup.RECORD, rarity=0.79, find=same_plant),
    FactShape("same_studio", FactGroup.RECORD, rarity=0.93, find=same_studio),
)


def _distance(context: FactContext, role: str, phrase: str) -> str | None:
    company = _one(context.release, role)
    if company is None:
        return None
    miles = context.miles_to(company)
    if miles is None:
        return None
    return f"{phrase} {company.name}, {miles} miles from here"


def _made_at(context: FactContext, role: str, phrase: str) -> str | None:
    company = _one(context.release, role)
    return None if company is None else f"{phrase} {company.name}"


def _one(release: Release, role: str) -> Company | None:
    companies = release.made_by(role)
    return companies[0] if len(companies) == 1 else None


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
            return f"{phrase} {named(other_release)}{suffix}"
    return None
