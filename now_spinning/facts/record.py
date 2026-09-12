from __future__ import annotations

from ..collection.release import Company, Release
from .fact import FactContext, FactGroup, FactShape, possessive

PRESSED_BY = "Pressed By"
RECORDED_AT = "Recorded At"
PLACED_ROLES = (PRESSED_BY, RECORDED_AT)


def _one(release: Release, role: str) -> Company | None:
    made = release.made_by(role)
    return made[0] if len(made) == 1 else None


def recorded_then_pressed(context: FactContext) -> str | None:
    release = context.release
    if release.original_year is None or release.year is None:
        return None
    return f"Recorded in {release.original_year}, pressed in {release.year}"


def plant_distance(context: FactContext) -> str | None:
    pressed = _one(context.release, PRESSED_BY)
    if pressed is None:
        return None
    miles = context.miles_to(pressed)
    if miles is None:
        return None
    return f"Pressed at {pressed.name}, {miles} miles from here"


def studio_distance(context: FactContext) -> str | None:
    recorded = _one(context.release, RECORDED_AT)
    if recorded is None:
        return None
    miles = context.miles_to(recorded)
    if miles is None:
        return None
    return f"Recorded at {recorded.name}, {miles} miles from here"


def plant(context: FactContext) -> str | None:
    pressed = _one(context.release, PRESSED_BY)
    return None if pressed is None else f"Pressed at {pressed.name}"


def studio(context: FactContext) -> str | None:
    recorded = _one(context.release, RECORDED_AT)
    return None if recorded is None else f"Recorded at {recorded.name}"


def _shared(context: FactContext, role: str, phrase: str) -> str | None:
    for made in context.release.made_by(role):
        others = [
            release
            for release in context.others
            if any(c.discogs_id == made.discogs_id for c in release.made_by(role))
        ]
        if len(others) == 1:
            other = others[0]
            return f'{phrase} {possessive(other.artist)} "{other.title}"'
    return None


def same_plant(context: FactContext) -> str | None:
    return _shared(context, PRESSED_BY, "Pressed at the same plant as")


def same_studio(context: FactContext) -> str | None:
    return _shared(context, RECORDED_AT, "Recorded where")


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
