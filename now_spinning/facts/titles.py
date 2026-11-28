"""A title repeating inside one release is a reprise, and only a tracklist
whose parts are all called "Intro" gets that wrong. A title turning up on a
second release is a claim about two records, where short and generic titles
collide by chance, so it is held to the higher bar."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from ..collection.release import Release, Track
from ..collection.titles import normalize, similar_titles


def repeats_within(title: str) -> bool:
    folded = normalize(title)
    return len(folded) >= _MIN_REPRISE and folded not in _JOB_TITLES


_MIN_REPRISE = 4


def shared_with_collection(
    tracks: Iterable[Track], releases: Sequence[Release]
) -> tuple[Track, Release] | None:
    for track in tracks:
        if not _is_distinctive(track.title):
            continue
        for release in releases:
            if any(same(track.title, other.title) for other in release.tracks):
                return track, release
    return None


def _is_distinctive(title: str) -> bool:
    folded = normalize(title)
    return len(folded) >= _MIN_SHARED and folded not in _GENERIC


_MIN_SHARED = 6
_JOB_TITLES = frozenset({"intro", "outro", "untitled"})

_GENERIC = _JOB_TITLES | frozenset(
    {
        "interlude",
        "reprise",
        "medley",
        "finale",
        "theme",
        "prelude",
        "overture",
        "epilogue",
        "coda",
        "encore",
        "instrumental",
        "the end",
        "the beginning",
    }
)


def same(a: str, b: str) -> bool:
    return similar_titles(a, b) >= _SAME


_SAME = 0.9
"""Above the bar a find holds an identification to, because this is a claim that two
records share a work rather than one reading of one identification."""
