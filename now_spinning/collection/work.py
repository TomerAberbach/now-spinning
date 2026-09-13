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
class WorkName:
    """One other name of a track's work, and whether every work filed under
    that name is the track's artist's."""

    name: str
    unambiguous: bool = False


@dataclass(frozen=True)
class WorkFacts:
    """What the works filed under a track's title say about it.
    ``unambiguous`` is whether every work filed under the title is credited
    to the track's artist, so the title alone names their work whoever is
    performing it. ``names`` is the other names of the works credited to
    them, in any language, each answering the same question for itself."""

    unambiguous: bool = False
    names: tuple[WorkName, ...] = ()

    def unambiguous_as(self, name: str | None) -> bool:
        """Whether ``name``, the title where None, names the artist's work
        alone."""
        if name is None:
            return self.unambiguous
        return any(other.name == name and other.unambiguous for other in self.names)
