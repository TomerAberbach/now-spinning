"""Facts about the record itself: where and when it was made.

Most of what Discogs holds about a release is printed on the object the
listener has in their hand while a side ends. The label, the catalogue
number, the year on the back cover: saying those back is telling someone
what they are looking at. What is here is what the sleeve leaves out. A
reissue does not print the year it was recorded, a record never prints the
plant that pressed it, and no record names another record on the same
shelf.

The distance shapes sit above the ones that name the same place without a
number, and both are offered: where no distance can be worked out the
plainer sentence is what gets said, so a geocoder that answers nothing
costs a number rather than a fact.
"""

from __future__ import annotations

from ..collection.release import Company, Release
from .fact import Context, Group, Shape, possessive

PRESSED_BY = "Pressed By"
RECORDED_AT = "Recorded At"
# The roles worth an address. Every other company a release names had no
# hand in where it was made.
PLACED_ROLES = (PRESSED_BY, RECORDED_AT)


def _one(release: Release, role: str) -> Company | None:
    """The company in this role, where the release names exactly one.

    A release naming two plants was pressed at one of them and nothing says
    which, so a sentence naming either would be a guess.
    """
    made = release.made_by(role)
    return made[0] if len(made) == 1 else None


def recorded_then_pressed(context: Context) -> str | None:
    """C1. This copy was pressed long after the record was made."""
    release = context.release
    if release.original_year is None or release.year is None:
        return None
    return f"Recorded in {release.original_year}, pressed in {release.year}"


def plant_distance(context: Context) -> str | None:
    """C2. Where the copy was pressed, and how far off that is."""
    pressed = _one(context.release, PRESSED_BY)
    if pressed is None:
        return None
    miles = context.miles_to(pressed)
    if miles is None:
        return None
    return f"Pressed at {pressed.name}, {miles} miles from here"


def studio_distance(context: Context) -> str | None:
    """C4. Where the record was made, and how far off that is."""
    recorded = _one(context.release, RECORDED_AT)
    if recorded is None:
        return None
    miles = context.miles_to(recorded)
    if miles is None:
        return None
    return f"Recorded at {recorded.name}, {miles} miles from here"


def plant(context: Context) -> str | None:
    """C3. Where the copy on the platter was pressed."""
    pressed = _one(context.release, PRESSED_BY)
    return None if pressed is None else f"Pressed at {pressed.name}"


def studio(context: Context) -> str | None:
    """C5. Where the record was made."""
    recorded = _one(context.release, RECORDED_AT)
    return None if recorded is None else f"Recorded at {recorded.name}"


def _shared(context: Context, role: str, phrase: str) -> str | None:
    """One other record on the shelf made in the same place, where there is
    exactly one. Two would need choosing between, and a sentence naming the
    first of them says nothing about the second.

    Every place the release names is considered, not only a release that
    names one. Which of three studios a record was made in is a question
    this cannot answer, but whether two records passed through the same one
    is not that question.
    """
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


def same_plant(context: Context) -> str | None:
    """C6. One other record here came out of the same plant."""
    return _shared(context, PRESSED_BY, "Pressed at the same plant as")


def same_studio(context: Context) -> str | None:
    """C7. One other record here was made in the same room."""
    return _shared(context, RECORDED_AT, "Recorded where")


SHAPES = (
    Shape(
        "recorded_then_pressed", Group.RECORD, rarity=0.51, find=recorded_then_pressed
    ),
    Shape("plant_distance", Group.RECORD, rarity=0.8, find=plant_distance),
    Shape("studio_distance", Group.RECORD, rarity=0.95, find=studio_distance),
    Shape("plant", Group.RECORD, rarity=0.56, find=plant),
    Shape("studio", Group.RECORD, rarity=0.91, find=studio),
    Shape("same_plant", Group.RECORD, rarity=0.79, find=same_plant),
    Shape("same_studio", Group.RECORD, rarity=0.93, find=same_studio),
)
