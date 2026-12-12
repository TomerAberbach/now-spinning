from __future__ import annotations

from enum import StrEnum


class IdleSlot(StrEnum):
    LISTENING = "listening"
    DISTANCE = "distance"
    TRACE = "trace"
    CLOCK = "clock"
    DECADES = "decades"
    CONNECTIONS = "connections"
    COLLECTION = "collection"
    GENRES = "genres"
    MOST_PLAYED = "most-played"
    ORIGINS = "origins"


ROTATION = tuple(IdleSlot)
"""In the order the slots are declared."""


def slot_after(slot: IdleSlot) -> IdleSlot:
    return slots_from(slot)[1]


def slots_from(first: IdleSlot) -> tuple[IdleSlot, ...]:
    """Every slot in rotation order, beginning with ``first``."""
    at = ROTATION.index(first)
    return ROTATION[at:] + ROTATION[:at]
