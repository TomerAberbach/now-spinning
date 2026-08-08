"""Which titles count as the same title, and where else one turns up.

Two shapes ask this and they carry different risks, so they are held to
different bars. A title repeating inside one release is a reprise, and the
only way to get that wrong is a tracklist whose parts are all called
"Intro". A title turning up on a second release is a claim about two
records, and there the risk is coincidence: short and generic titles
collide across a shelf constantly, and saying so once wrongly costs more
than saying so rightly ten times gains.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from ..collection.collection import similar_titles
from ..collection.release import Release, Track

# What two titles must score to be called the same piece. Higher than the
# bar matching holds an identification to, because an identification is one
# reading of one recording and this is a claim that two records share a
# song.
_SAME = 0.9

# Titles that name a track's job rather than a piece of music, which is why
# they repeat across records that have nothing to do with each other.
_GENERIC = frozenset(
    {
        "intro",
        "outro",
        "untitled",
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

# Below this a title is too short to collide by anything but chance.
_MIN_SHARED = 6


def same(a: str, b: str) -> bool:
    return similar_titles(a, b) >= _SAME


def repeats_within(title: str) -> bool:
    """Whether a title is worth reporting as coming back on a later side."""
    stripped = title.strip().lower()
    return len(stripped) >= 4 and stripped not in {"intro", "outro", "untitled"}


def travels(title: str) -> bool:
    """Whether a title is distinctive enough to claim two records share it."""
    stripped = title.strip().lower()
    return len(stripped) >= _MIN_SHARED and stripped not in _GENERIC


def elsewhere(
    tracks: Iterable[Track], shelf: Sequence[Release]
) -> tuple[Track, Release] | None:
    """The first of these tracks that another release also has, and where.

    Answers with one pair rather than all of them, because a fact names one
    record and the first is as good as any: a shelf holding two copies of a
    song is reported through whichever it reaches first, and the shape says
    nothing about there being only one.
    """
    for track in tracks:
        if not travels(track.title):
            continue
        for release in shelf:
            if any(same(track.title, other.title) for other in release.tracks):
                return track, release
    return None
