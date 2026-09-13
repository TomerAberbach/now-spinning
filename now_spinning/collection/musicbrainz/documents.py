"""What MusicBrainz's documents mean. A work document lists its aliases and
its relations, and a relation to an artist credits the work to them."""

from __future__ import annotations

import re
from typing import Any

from ...files import as_array, as_object
from ..work import Work, WorkCredit

# Lucene syntax inside a phrase, escaped so a title is searched for as text.
_PHRASE_SPECIAL_RE = re.compile(r'(["\\])')

# The relation types that credit a work to who wrote it. A performance
# relation links a recording, and a work's other relations link other works.
_WRITING_ROLES = frozenset({"composer", "lyricist", "writer", "librettist", "arranger"})


def phrase(text: str) -> str:
    return '"' + _PHRASE_SPECIAL_RE.sub(r"\\\1", text) + '"'


def works_query(title: str) -> str:
    """A work filed under ``title`` in any language: as its title, or as one
    of its aliases."""
    quoted = phrase(title)
    return f"work:{quoted} OR alias:{quoted}"


def parse_work_search(payload: dict[str, Any]) -> tuple[int, tuple[Work, ...]]:
    """The count of everything the search matched, and the page served."""
    count = payload.get("count")
    works = tuple(
        work
        for document in as_array(payload.get("works"))
        if (work := _work(as_object(document))) is not None
    )
    return (count if isinstance(count, int) else len(works)), works


def _work(document: dict[str, Any]) -> Work | None:
    work_id = document.get("id")
    title = document.get("title")
    if not isinstance(work_id, str) or not isinstance(title, str):
        return None
    names = [title, *_alias_names(document)]
    return Work(
        work_id=work_id,
        names=tuple(dict.fromkeys(name for name in names if name)),
        credits=tuple(_credits(document)),
    )


def _alias_names(document: dict[str, Any]) -> list[str]:
    return [
        name
        for alias in as_array(document.get("aliases"))
        if isinstance(name := as_object(alias).get("name"), str)
    ]


def _credits(document: dict[str, Any]) -> list[WorkCredit]:
    credits: list[WorkCredit] = []
    for relation in as_array(document.get("relations")):
        fields = as_object(relation)
        if fields.get("type") not in _WRITING_ROLES:
            continue
        artist = as_object(fields.get("artist"))
        artist_id, name = artist.get("id"), artist.get("name")
        if isinstance(artist_id, str) and isinstance(name, str):
            credits.append(WorkCredit(artist_id=artist_id, name=name))
    return credits


def parse_artist_names(document: dict[str, Any]) -> tuple[str, ...]:
    """The artist's name, sort name and aliases, the name first."""
    names = [document.get("name"), document.get("sort-name"), *_alias_names(document)]
    return tuple(dict.fromkeys(name for name in names if isinstance(name, str)))
