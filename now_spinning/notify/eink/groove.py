"""How much groove the needle has traced: its length and the platter's
turns, worked back from how long each side played."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ...collection.places import KM_PER_MILE
from ...collection.release import VinylFormat
from ...history.lines import PlaybackLine


@dataclass(frozen=True)
class Groove:
    miles: float
    turns: int


def groove_traced(
    playbacks: Iterable[PlaybackLine],
    format_of: Callable[[PlaybackLine], VinylFormat | None],
) -> Groove:
    """A playback runs from the needle drop to idle, so the gaps and the
    run-out it plays through count. A record whose format is unknown is taken
    for an LP."""
    meters = total_turns = 0.0
    for playback in playbacks:
        seconds = (playback.ends_at - playback.started_at).total_seconds()
        speed = _speed(format_of(playback))
        turns = seconds * speed.rpm / 60
        total_turns += turns
        meters += turns * 2 * math.pi * speed.mean_radius_m
    return Groove(miles=meters / 1000 / KM_PER_MILE, turns=round(total_turns))


@dataclass(frozen=True)
class _Speed:
    rpm: float
    mean_radius_m: float


def _speed(vinyl_format: VinylFormat | None) -> _Speed:
    """A record's speed, and the radius the needle averages over a side,
    taking every side to fill its record from the lead-in to the innermost
    groove the standard allows, the radius falling evenly with time."""
    diameter_in = vinyl_format and vinyl_format.diameter_in
    size = _SIZES.get(diameter_in or _LP, _SIZES[_LP])
    return _Speed(
        rpm=(vinyl_format and vinyl_format.rpm) or size.rpm,
        mean_radius_m=(size.outer_mm + size.inner_mm) / 2 / 1000,
    )


@dataclass(frozen=True)
class _Size:
    rpm: float
    """What a record of the size turns at where Discogs lists no speed."""
    outer_mm: float
    """The radius the grooves start at, past the lead-in."""
    inner_mm: float
    """The radius of the innermost groove."""


_SIZES = {
    12: _Size(rpm=100 / 3, outer_mm=146.3, inner_mm=60.3),
    10: _Size(rpm=100 / 3, outer_mm=120.7, inner_mm=60.3),
    7: _Size(rpm=45, outer_mm=84.2, inner_mm=53.2),
}
"""By diameter in inches. The radii are from IEC 60098. A size not listed is taken
for an LP."""

_LP = 12
