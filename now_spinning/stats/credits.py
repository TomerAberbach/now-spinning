from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..collection.release import Release
from .origins import making_companies


@dataclass(frozen=True)
class SharedCredit:
    name: str
    indexes: tuple[int, ...]
    """Of the releases it is credited on, among those asked about."""


def in_order_of_release(releases: Sequence[Release]) -> list[Release]:
    """By the year each first came out, those with no year last."""
    return sorted(
        releases,
        key=lambda release: (
            release.original_year is None,
            release.original_year or 0,
            release.title,
        ),
    )


def shared_credits(releases: Sequence[Release]) -> list[SharedCredit]:
    """Each name credited on more than one of ``releases``: a person in a
    track's personnel or a company that did a stage of the record's making.
    The name on the most comes first, and names on as many by name."""
    indexes: dict[tuple[str, str], list[int]] = {}
    names: dict[tuple[str, str], str] = {}
    for at, release in enumerate(releases):
        for key, name in _credited_names(release).items():
            indexes.setdefault(key, []).append(at)
            names[key] = name
    shared = [
        SharedCredit(names[key], tuple(at))
        for key, at in indexes.items()
        if len(at) > 1
    ]
    return sorted(shared, key=lambda credit: (-len(credit.indexes), credit.name))


def _credited_names(release: Release) -> dict[tuple[str, str], str]:
    """Each name the record credits, keyed a person by the name, since
    Discogs gives personnel no ID, and a company by its Discogs ID."""
    people = {
        ("person", person.name): person.name
        for track in release.tracks
        for person in track.personnel
    }
    companies = {
        ("company", f"{company.discogs_id}"): company.name
        for company in making_companies(release)
    }
    return people | companies
