"""What a collection holds about works: the compositions its tracks are
recordings of, as MusicBrainz files them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WorkCredit:
    """One artist a work is credited to, by the source's own id."""

    artist_id: str
    name: str


@dataclass(frozen=True)
class Work:
    """``names`` is every name the work is filed under, its title first."""

    work_id: str
    names: tuple[str, ...]
    credits: tuple[WorkCredit, ...]


@dataclass(frozen=True)
class WorkFacts:
    """What the works filed under a track's title say about it. ``names`` is
    the other names of the works credited to the track's artist, in any
    language. ``unambiguous`` is whether every work filed under the title is
    credited to that artist, so the title alone names their work whoever is
    performing it."""

    names: tuple[str, ...] = ()
    unambiguous: bool = False
