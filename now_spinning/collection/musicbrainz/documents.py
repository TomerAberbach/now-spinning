"""What MusicBrainz's documents mean. A work document lists its aliases and
its relations, and a relation to an artist credits the work to them."""

from __future__ import annotations

import re
from typing import Any

from ...files import as_array, as_object
from ..work import FiledTrack, ReleaseListing, Work, WorkCredit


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


def releases_query(title: str, artist: str) -> str:
    """A release filed under ``title`` credited to ``artist``. The credit is
    searched as a phrase in the combined credit, which finds a first credit
    however the rest is joined; the field of any one artist's name finds
    nothing for a credit of two."""
    return f"release:{phrase(title)} AND artist:{phrase(artist)}"


def phrase(text: str) -> str:
    return '"' + _PHRASE_SPECIAL_RE.sub(r"\\\1", text) + '"'


def parse_release_search(payload: dict[str, Any]) -> tuple[ReleaseListing, ...]:
    return tuple(
        listing
        for document in as_array(payload.get("releases"))
        if (listing := _listing(as_object(document))) is not None
    )


def _listing(document: dict[str, Any]) -> ReleaseListing | None:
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
    return ReleaseListing(
        release_id=release_id,
        formats=tuple(
            fmt for medium in media if isinstance(fmt := medium.get("format"), str)
        ),
        track_count=track_count,
    )


def parse_release_tracks(payload: dict[str, Any]) -> tuple[FiledTrack, ...]:
    """The tracks across every medium, in order. A length is the track's
    where the release lists one and the recording's otherwise."""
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
                    title=title, length_ms=length if isinstance(length, int) else None
                )
            )
    return tuple(tracks)


def discogs_url(entity: str, discogs_id: int) -> str:
    """The form MusicBrainz files a link to a Discogs page under."""
    return f"https://www.discogs.com/{entity}/{discogs_id}"


def parse_linked(payload: dict[str, Any], target: str) -> tuple[str, ...]:
    """The ids of the ``target`` entities a URL lookup links to, where
    ``target`` is a relation's target type: release or release_group."""
    linked = (
        as_object(as_object(relation).get(target)).get("id")
        for relation in as_array(payload.get("relations"))
    )
    return tuple(target_id for target_id in linked if isinstance(target_id, str))


def release_groups_query(title: str, artist: str) -> str:
    """An album filed under ``title`` credited to ``artist``, the credit
    searched as ``releases_query`` searches it."""
    return f"releasegroup:{phrase(title)} AND artist:{phrase(artist)}"


def barcodes_query(barcodes: tuple[str, ...]) -> str:
    """A release filed under any of ``barcodes``. A UPC is filed as twelve
    digits or as the EAN of thirteen with a leading zero, so both are asked."""
    forms = dict.fromkeys(
        form
        for barcode in barcodes
        for form in (barcode, barcode.lstrip("0"), barcode.zfill(_EAN_DIGITS))
        if form
    )
    return f"barcode:({' OR '.join(forms)})"


_EAN_DIGITS = 13


def parse_exact_ids(payload: dict[str, Any], key: str) -> tuple[str, ...]:
    """The ids of what the search under ``key`` matched exactly. A lower score
    is a namesake or another edition: a live album, a deluxe one."""
    return tuple(
        found_id
        for document in as_array(payload.get(key))
        if as_object(document).get("score") == _EXACT_SCORE
        and isinstance(found_id := as_object(document).get("id"), str)
    )


_EXACT_SCORE = 100
