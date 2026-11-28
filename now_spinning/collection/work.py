"""What a collection holds about works: the compositions its tracks are
performances of, as MusicBrainz files them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..files import as_array, as_object


@dataclass(frozen=True)
class Work:
    names: tuple[str, ...]
    """Every name the work is filed under, its title first."""
    credits: tuple[str, ...]
    """The name of each artist the work is credited to."""


@dataclass(frozen=True)
class WorkName:
    """One other name of a track's work, and whether every work filed under
    that name is the track's artist's."""

    name: str
    unambiguous: bool = False


@dataclass(frozen=True)
class WorkFacts:
    """What the works filed under a track's title say about it."""

    unambiguous: bool = False
    """Whether every work filed under the title is credited to the track's artist, so
    the title alone names their work whoever is performing it."""
    names: tuple[WorkName, ...] = ()
    """The other names of the works credited to the track's artist, in any language,
    each answering the same question for itself."""

    def unambiguous_as(self, name: str | None) -> bool:
        """Whether ``name``, the title where None, names the artist's work
        alone."""
        if name is None:
            return self.unambiguous
        return any(other.name == name and other.unambiguous for other in self.names)

    def as_document(self) -> dict[str, Any]:
        return {
            "unambiguous": self.unambiguous,
            "names": [
                {"name": name.name, "unambiguous": name.unambiguous}
                for name in self.names
            ],
        }

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> WorkFacts:
        return cls(
            unambiguous=bool(document.get("unambiguous")),
            names=tuple(
                WorkName(
                    name=str(item["name"]), unambiguous=bool(item.get("unambiguous"))
                )
                for item in map(as_object, as_array(document.get("names")))
                if item.get("name")
            ),
        )


@dataclass(frozen=True)
class FiledRelease:
    """One release a search found."""

    release_id: str
    formats: tuple[str, ...]
    """Every medium's format."""
    track_count: int
    """The tracks across every medium."""

    @property
    def on_vinyl(self) -> bool:
        return any("vinyl" in fmt.lower() for fmt in self.formats)


@dataclass(frozen=True)
class FiledTrack:
    """One track of a filed release, in tracklist order across its media."""

    title: str
    duration_ms: int | None
    """None where the source lists none."""
