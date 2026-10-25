"""What MusicBrainz's documents mean. A work document lists its aliases and
its relations, and a relation to an artist credits the work to them."""

from __future__ import annotations

import re
from typing import Any

from ...files import as_array, as_object
from ..work import FiledRelease, FiledTrack, Work, WorkCredit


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
    title = document.get("title")
    if not isinstance(document.get("id"), str) or not isinstance(title, str):
        return None
    names = [title, *_alias_names(document)]
    return Work(
        names=tuple(dict.fromkeys(name for name in names if name)),
        credits=tuple(_credits(document)),
    )


def _credits(document: dict[str, Any]) -> list[WorkCredit]:
    credits: list[WorkCredit] = []
    for relation in as_array(document.get("relations")):
        fields = as_object(relation)
        if fields.get("type") not in _WRITING_ROLES:
            continue
        artist = as_object(fields.get("artist"))
        name = artist.get("name")
        if isinstance(artist.get("id"), str) and isinstance(name, str):
            credits.append(WorkCredit(name=name))
    return credits


_PHRASE_SPECIAL_RE = re.compile(r'(["\\])')
"""Lucene syntax inside a phrase, escaped so a title is searched for as text."""

_WRITING_ROLES = frozenset({"composer", "lyricist", "writer", "librettist", "arranger"})
"""The relation types that credit a work to who wrote it. A performance relation links a
recording, and a work's other relations link other works."""


def artists_query(name: str) -> str:
    """An artist filed under ``name`` in any language: as their name, or as
    one of their aliases."""
    quoted = phrase(name)
    return f"artist:{quoted} OR alias:{quoted}"


def parse_artist_search(payload: dict[str, Any]) -> tuple[tuple[str, ...], ...]:
    """Each artist found, best first, as every name they are filed under."""
    return tuple(
        names
        for document in as_array(payload.get("artists"))
        if (names := parse_artist_names(as_object(document)))
    )


def parse_artist_names(document: dict[str, Any]) -> tuple[str, ...]:
    """The artist's name, sort name and aliases, the name first."""
    names = [document.get("name"), document.get("sort-name"), *_alias_names(document)]
    return tuple(dict.fromkeys(name for name in names if isinstance(name, str)))


def _alias_names(document: dict[str, Any]) -> list[str]:
    return [
        name
        for alias in as_array(document.get("aliases"))
        if isinstance(name := as_object(alias).get("name"), str)
    ]


def releases_query(title: str, artist: str | None) -> str:
    """A release filed under ``title`` credited to ``artist``, or to the
    "Various Artists" MusicBrainz credits a compilation to where ``artist`` is
    None. The credit is searched as a phrase in the combined credit, which
    finds a first credit however the rest is joined; the field of any one
    artist's name finds nothing for a credit of two."""
    credit = _VARIOUS_ARTISTS if artist is None else artist
    return f"release:{phrase(title)} AND artist:{phrase(credit)}"


_VARIOUS_ARTISTS = "Various Artists"


def phrase(text: str) -> str:
    return '"' + _PHRASE_SPECIAL_RE.sub(r"\\\1", text) + '"'


def parse_release_search(payload: dict[str, Any]) -> tuple[FiledRelease, ...]:
    return tuple(
        filed_release
        for document in as_array(payload.get("releases"))
        if (filed_release := _filed_release(as_object(document))) is not None
    )


def _filed_release(document: dict[str, Any]) -> FiledRelease | None:
    release_id = document.get("id")
    if not isinstance(release_id, str):
        return None
    media = [as_object(medium) for medium in as_array(document.get("media"))]
    track_count = document.get("track-count")
    if not isinstance(track_count, int):
        track_count = sum(
            count
            for medium in media
            if isinstance(count := medium.get("track-count"), int)
        )
    return FiledRelease(
        release_id=release_id,
        formats=tuple(
            fmt for medium in media if isinstance(fmt := medium.get("format"), str)
        ),
        track_count=track_count,
    )


def parse_release_tracks(payload: dict[str, Any]) -> tuple[FiledTrack, ...]:
    """The tracks across every medium, in order. A duration is the track's
    where the release lists one and the MusicBrainz recording's otherwise."""
    tracks: list[FiledTrack] = []
    for medium in as_array(payload.get("media")):
        for track in as_array(as_object(medium).get("tracks")):
            fields = as_object(track)
            title = fields.get("title")
            if not isinstance(title, str):
                continue
            length = fields.get("length")
            if not isinstance(length, int):
                length = as_object(fields.get("recording")).get("length")
            tracks.append(
                FiledTrack(
                    title=title, duration_ms=length if isinstance(length, int) else None
                )
            )
    return tuple(tracks)
