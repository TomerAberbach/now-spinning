"""How much groove the needle has traced: its length and the platter's
turns, worked back from how long each side played."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

from ..collection.release import Release, VinylFormat
from ..history.lines import PlaybackLine


@dataclass(frozen=True)
class Groove:
    km: float
    turns: int


def groove_traced(
    playbacks: Iterable[PlaybackLine], releases: Iterable[Release]
) -> Groove:
    """A playback runs from the needle drop to idle, so the gaps and the
    run-out it plays through count. A record whose format is unknown is taken
    for a 12-inch record."""
    by_id = {release.discogs_id: release for release in releases}
    meters = total_turns = 0.0
    for playback in playbacks:
        seconds = playback.seconds
        speed = _speed(_format_of(playback, by_id))
        turns = seconds * speed.rpm / 60
        total_turns += turns
        meters += turns * 2 * math.pi * speed.mean_radius_m
    return Groove(km=meters / 1000, turns=round(total_turns))


def _format_of(playback: PlaybackLine, by_id: dict[int, Release]) -> VinylFormat | None:
    release = by_id.get(playback.release_id) if playback.release_id else None
    if release is None or playback.side is None:
        return None
    return release.format_of(playback.side)


@dataclass(frozen=True)
class _Speed:
    rpm: float
    mean_radius_m: float


def _speed(vinyl_format: VinylFormat | None) -> _Speed:
    """A record's speed, and the radius the needle averages over a side,
    taking every side to fill its record from the lead-in to the innermost
    groove the standard allows, the radius falling evenly with time."""
    diameter_in = vinyl_format and vinyl_format.diameter_in
    size = _SIZES.get(diameter_in or _TWELVE_INCH, _SIZES[_TWELVE_INCH])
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
for 12 inches."""

_TWELVE_INCH = 12
