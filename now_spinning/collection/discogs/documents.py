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
    match = _DURATION_RE.match(duration) if isinstance(duration, str) else None
    if not match:
        return None
    hours = int(match.group(1)) if match.group(1) else 0
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def _track(entry: dict[str, Any]) -> Track | None:
    """None for a heading, which has a blank position."""
    position = (entry.get("position") or "").strip()
    if not position:
        return None
    return Track(
        position=position,
        title=(entry.get("title") or "").strip(),
        duration_ms=_duration_ms(entry.get("duration")),
        artists=tuple(_track_artists(entry)),
        credits=_credits(entry.get("extraartists")),
    )


def _tracks(release: dict[str, Any]) -> tuple[Track, ...]:
    entries = (_track(as_object(t)) for t in as_array(release.get("tracklist")))
    return tuple(track for track in entries if track is not None)


_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)$")


def _normalize_artist(name: str) -> str:
    """Without Discogs's same-name suffix: "Couch (15)" is the 15th artist
    named Couch."""
    parts = (_DISAMBIGUATION_RE.sub("", part.strip()) for part in name.split(","))
    return ", ".join(part for part in parts if part)


def _primary_artist(release: dict[str, Any]) -> str:
    names = (as_object(a).get("name") or "" for a in as_array(release.get("artists")))
    return _normalize_artist(", ".join(n for n in names if n))


def _cover_image(release: dict[str, Any]) -> str | None:
    for image in as_array(release.get("images")):
        uri = as_object(image).get("uri")
        if uri:
            return cast("str", uri)
    return None


def _track_artists(track: dict[str, Any]) -> list[str]:
    names = (as_object(a).get("name") or "" for a in as_array(track.get("artists")))
    return [_normalize_artist(name) for name in names if name]


def formats_are_vinyl(formats: Any) -> bool:
    return any(as_object(f).get("name") == "Vinyl" for f in as_array(formats))


def _names(value: Any) -> tuple[str, ...]:
    stripped = (item.strip() for item in as_array(value) if isinstance(item, str))
    return tuple(item for item in stripped if item)


def _added_at(item: dict[str, Any]) -> str | None:
    """In UTC, because Discogs answers in the offset the owner was in at the
    time, and such strings sort by their digits."""
    added = item.get("date_added")
    if not isinstance(added, str):
        return None
    try:
        return datetime.fromisoformat(added).astimezone(UTC).isoformat()
    except ValueError:
        return None


def _rating(item: dict[str, Any]) -> int | None:
    """Discogs answers 0 for a record nobody rated."""
    rating = item.get("rating")
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        return None
    return rating


_ROLE_QUALIFIER_RE = re.compile(r"\s*\[([^\]]*)\]")


def _credits(value: Any) -> tuple[Credit, ...]:
    found: list[Credit] = []
    for entry in as_array(value):
        fields = as_object(entry)
        name = _normalize_artist((fields.get("name") or "").strip())
        roles = fields.get("role")
        if not name or not isinstance(roles, str):
            continue
        for role in roles.split(","):
            uncredited = "uncredited" in role.lower()
            bare = _ROLE_QUALIFIER_RE.sub("", role).strip()
            if bare:
                found.append(Credit(name=name, role=bare, uncredited=uncredited))
    return tuple(found)


def _companies(value: Any) -> tuple[Company, ...]:
    found: list[Company] = []
    for entry in as_array(value):
        fields = as_object(entry)
        company_id = fields.get("id")
        name = (fields.get("name") or "").strip()
        role = (fields.get("entity_type_name") or "").strip()
        if isinstance(company_id, int) and name and role:
            found.append(Company(discogs_id=company_id, name=name, role=role))
    return tuple(found)


def _year(value: Any) -> int | None:
    """Discogs answers 0 for a release it has no year for."""
    return value if isinstance(value, int) and value > 0 else None


def _country(release: dict[str, Any]) -> str | None:
    country = release.get("country")
    return country.strip() or None if isinstance(country, str) else None


def normalize_release(
    release: dict[str, Any],
    listed: dict[str, Any],
    master: dict[str, Any] | None = None,
) -> Release:
    original = _year((master or {}).get("year"))
    pressed = _year(release.get("year"))
    return Release(
        discogs_id=release["id"],
        title=release.get("title") or "",
        artist=_primary_artist(release),
        tracks=_tracks(release),
        cover_image=_cover_image(release),
        genres=_names(release.get("genres")),
        styles=_names(release.get("styles")),
        date_added=_added_at(listed),
        rating=_rating(listed),
        year=pressed,
        # A master dated the same year as the pressing is the original.
        original_year=original if original != pressed else None,
        country=_country(release),
        companies=_companies(release.get("companies")),
        credits=_credits(release.get("extraartists")),
    )
