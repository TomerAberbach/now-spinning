from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast

from ...files import as_array, as_object
from ..release import Company, Credit, Release, Track


class UnexpectedPayload(ValueError):
    """Raised where a lenient reading would answer a collection of nothing,
    which would be saved over the cache and swapped in as a successful pass."""


def required_listing(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise UnexpectedPayload(f"{field} is {type(value).__name__}, not a list")
    return cast("list[Any]", value)


_DURATION_RE = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")


def _duration_ms(duration: Any) -> int | None:
    duration_match = _DURATION_RE.match(duration) if isinstance(duration, str) else None
    if not duration_match:
        return None
    hours = int(duration_match.group(1)) if duration_match.group(1) else 0
    minutes = int(duration_match.group(2))
    seconds = int(duration_match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def _track(track_document: dict[str, Any]) -> Track | None:
    """None for a heading, which has a blank position."""
    position = (track_document.get("position") or "").strip()
    if not position:
        return None
    return Track(
        position=position,
        title=(track_document.get("title") or "").strip(),
        duration_ms=_duration_ms(track_document.get("duration")),
        artists=tuple(_track_artists(track_document)),
        credits=_credits(track_document.get("extraartists")),
    )


def _flattened(tracklist: Any) -> list[dict[str, Any]]:
    """Discogs lists a work of several movements as an index track whose
    ``sub_tracks`` are the tracks, each with its own position and duration.
    An index track with no sub-tracks is read as the track it lists itself
    as."""
    flattened: list[dict[str, Any]] = []
    for track_document in as_array(tracklist):
        track_document = as_object(track_document)
        sub_tracks = as_array(track_document.get("sub_tracks"))
        if track_document.get("type_") == "index" and sub_tracks:
            flattened.extend(as_object(sub_track) for sub_track in sub_tracks)
        else:
            flattened.append(track_document)
    return flattened


def _tracks(release_document: dict[str, Any]) -> tuple[Track, ...]:
    parsed_tracks = (
        _track(track_document)
        for track_document in _flattened(release_document.get("tracklist"))
    )
    return tuple(track for track in parsed_tracks if track is not None)


_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)$")


def _normalize_artist(name: str) -> str:
    """Without Discogs's same-name suffix: "Couch (15)" is the 15th artist
    named Couch."""
    parts = (_DISAMBIGUATION_RE.sub("", part.strip()) for part in name.split(","))
    return ", ".join(part for part in parts if part)


def _primary_artist(release_document: dict[str, Any]) -> str:
    names = (
        as_object(artist_document).get("name") or ""
        for artist_document in as_array(release_document.get("artists"))
    )
    return _normalize_artist(", ".join(name for name in names if name))


def _cover_image(release_document: dict[str, Any]) -> str | None:
    for image_document in as_array(release_document.get("images")):
        uri = as_object(image_document).get("uri")
        if uri:
            return cast("str", uri)
    return None


def _track_artists(track_document: dict[str, Any]) -> list[str]:
    names = (
        as_object(artist_document).get("name") or ""
        for artist_document in as_array(track_document.get("artists"))
    )
    return [_normalize_artist(name) for name in names if name]


def formats_are_vinyl(formats: Any) -> bool:
    return any(
        as_object(format_document).get("name") == "Vinyl"
        for format_document in as_array(formats)
    )


def _names(value: Any) -> tuple[str, ...]:
    stripped = (item.strip() for item in as_array(value) if isinstance(item, str))
    return tuple(item for item in stripped if item)


def _added_at(listing_document: dict[str, Any]) -> str | None:
    """In UTC, because Discogs answers in the offset the owner was in at the
    time, and such strings sort by their digits."""
    added = listing_document.get("date_added")
    if not isinstance(added, str):
        return None
    try:
        return datetime.fromisoformat(added).astimezone(UTC).isoformat()
    except ValueError:
        return None


def _rating(listing_document: dict[str, Any]) -> int | None:
    """Discogs answers 0 for a record nobody rated."""
    rating = listing_document.get("rating")
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        return None
    return rating


_ROLE_QUALIFIER_RE = re.compile(r"\s*\[([^\]]*)\]")
# A comma outside a qualifier's brackets: "Guitar [Acoustic, Electric], Vocals"
# is two roles.
_ROLE_SEPARATOR_RE = re.compile(r",(?![^\[]*\])")


def _credits(value: Any) -> tuple[Credit, ...]:
    found: list[Credit] = []
    for item in as_array(value):
        credit_document = as_object(item)
        name = _normalize_artist((credit_document.get("name") or "").strip())
        roles = credit_document.get("role")
        if not name or not isinstance(roles, str):
            continue
        for role in _ROLE_SEPARATOR_RE.split(roles):
            uncredited = "uncredited" in role.lower()
            bare = _ROLE_QUALIFIER_RE.sub("", role).strip()
            if bare:
                found.append(Credit(name=name, role=bare, uncredited=uncredited))
    return tuple(found)


def _companies(value: Any) -> tuple[Company, ...]:
    found: list[Company] = []
    for item in as_array(value):
        company_document = as_object(item)
        company_id = company_document.get("id")
        name = (company_document.get("name") or "").strip()
        role = (company_document.get("entity_type_name") or "").strip()
        if isinstance(company_id, int) and name and role:
            found.append(Company(discogs_id=company_id, name=name, role=role))
    return tuple(found)


def _year(value: Any) -> int | None:
    """Discogs answers 0 for a release it has no year for."""
    return value if isinstance(value, int) and value > 0 else None


def _country(release_document: dict[str, Any]) -> str | None:
    country = release_document.get("country")
    return country.strip() or None if isinstance(country, str) else None


def normalize_release(
    release_document: dict[str, Any],
    listing_document: dict[str, Any],
    master_document: dict[str, Any] | None = None,
) -> Release:
    original = _year((master_document or {}).get("year"))
    pressed = _year(release_document.get("year"))
    return Release(
        discogs_id=release_document["id"],
        title=release_document.get("title") or "",
        artist=_primary_artist(release_document),
        tracks=_tracks(release_document),
        cover_image=_cover_image(release_document),
        genres=_names(release_document.get("genres")),
        styles=_names(release_document.get("styles")),
        date_added=_added_at(listing_document),
        rating=_rating(listing_document),
        year=pressed,
        # A master dated the same year as the pressing is the original.
        original_year=original if original != pressed else None,
        country=_country(release_document),
        companies=_companies(release_document.get("companies")),
        credits=_credits(release_document.get("extraartists")),
    )
