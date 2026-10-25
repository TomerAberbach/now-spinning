from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast

from ...files import as_array, as_object
from ..release import Company, Personnel, Release, Track, VinylFormat


def required_listing(value: Any, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise UnexpectedPayload(f"{field} is {type(value).__name__}, not a list")
    return cast("list[Any]", value)


class UnexpectedPayload(ValueError):
    """Raised where a lenient parse would answer a collection of nothing,
    which would be saved over the cache and swapped in as a successful fetch."""


def formats_are_vinyl(formats: Any) -> bool:
    return any(
        as_object(format_document).get("name") == "Vinyl"
        for format_document in as_array(formats)
    )


def normalize_release(
    release_document: dict[str, Any],
    listing_document: dict[str, Any],
    master_document: dict[str, Any] | None,
) -> Release:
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
        original_year=_original_year(release_document, master_document, pressed),
        companies=_companies(release_document.get("companies")),
        master_id=master_id(release_document),
        formats=_vinyl_formats(release_document.get("formats")),
    )


def _original_year(
    release_document: dict[str, Any],
    master_document: dict[str, Any] | None,
    pressed: int | None,
) -> int | None:
    """A release Discogs groups under no master is the only version it lists,
    so the pressing is the first release. A master Discogs no longer serves
    leaves the first release undated."""
    if master_document is not None:
        return _year(master_document.get("year"))
    return pressed if master_id(release_document) is None else None


def master_id(release_document: dict[str, Any]) -> int | None:
    value = release_document.get("master_id")
    return value if isinstance(value, int) and value > 0 else None


def _year(value: Any) -> int | None:
    """Discogs answers 0 for a release it has no year for."""
    return value if isinstance(value, int) and value > 0 else None


def _primary_artist(release_document: dict[str, Any]) -> str | None:
    """None for a credit naming no one: a blank one, or the "Various" Discogs
    credits a compilation to, which reads as a name."""
    names = (
        as_object(artist_document).get("name") or ""
        for artist_document in as_array(release_document.get("artists"))
    )
    credit = _normalize_artist(", ".join(name for name in names if name))
    return None if not credit or credit == _VARIOUS else credit


_VARIOUS = "Various"


def _tracks(release_document: dict[str, Any]) -> tuple[Track, ...]:
    parsed_tracks = (
        _track(track_document)
        for track_document in _flattened(release_document.get("tracklist"))
    )
    return tuple(track for track in parsed_tracks if track is not None)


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
        personnel=_personnel(track_document.get("extraartists")),
    )


def _duration_ms(duration: Any) -> int | None:
    duration_match = _DURATION_RE.match(duration) if isinstance(duration, str) else None
    if not duration_match:
        return None
    hours = int(duration_match.group(1)) if duration_match.group(1) else 0
    minutes = int(duration_match.group(2))
    seconds = int(duration_match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


_DURATION_RE = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")


def _track_artists(track_document: dict[str, Any]) -> list[str]:
    names = (
        as_object(artist_document).get("name") or ""
        for artist_document in as_array(track_document.get("artists"))
    )
    return [_normalize_artist(name) for name in names if name]


def _personnel(value: Any) -> tuple[Personnel, ...]:
    found: list[Personnel] = []
    for item in as_array(value):
        person_document = as_object(item)
        name = _normalize_artist((person_document.get("name") or "").strip())
        roles = person_document.get("role")
        if not name or not isinstance(roles, str):
            continue
        for role in _ROLE_SEPARATOR_RE.split(roles):
            uncredited = "uncredited" in role.lower()
            bare = _ROLE_QUALIFIER_RE.sub("", role).strip()
            if bare:
                found.append(Personnel(name=name, role=bare, uncredited=uncredited))
    return tuple(found)


def _normalize_artist(name: str) -> str:
    """Without Discogs's same-name suffix: "Couch (15)" is the 15th artist
    named Couch."""
    parts = (_DISAMBIGUATION_RE.sub("", part.strip()) for part in name.split(","))
    return ", ".join(part for part in parts if part)


_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)$")
_ROLE_QUALIFIER_RE = re.compile(r"\s*\[([^\]]*)\]")
_ROLE_SEPARATOR_RE = re.compile(r",(?![^\[]*\])")
"""A comma outside a qualifier's brackets: "Guitar [Acoustic, Electric], Vocals" is two
roles."""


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


def _cover_image(release_document: dict[str, Any]) -> str | None:
    for image_document in as_array(release_document.get("images")):
        uri = as_object(image_document).get("uri")
        if uri:
            return cast("str", uri)
    return None


def _vinyl_formats(formats: Any) -> tuple[VinylFormat, ...]:
    """A side a record is pressed on one face of is listed as Single Sided."""
    vinyl_formats: list[VinylFormat] = []
    for format_document in as_array(formats):
        fields = as_object(format_document)
        if fields.get("name") != "Vinyl":
            continue
        descriptions = _names(fields.get("descriptions"))
        records = _quantity(fields.get("qty"))
        faces = 1 if "Single Sided" in descriptions else 2
        vinyl_formats.append(
            VinylFormat(
                sides=records * faces,
                diameter_in=_diameter_in(descriptions),
                rpm=_rpm(descriptions),
            )
        )
    return tuple(vinyl_formats)


def _quantity(qty: Any) -> int:
    """Discogs lists the quantity as a string."""
    try:
        records = int(qty)
    except (TypeError, ValueError):
        return 1
    return max(records, 1)


def _diameter_in(descriptions: tuple[str, ...]) -> int | None:
    found = _first_match(_DIAMETER_RE, descriptions)
    return None if found is None else int(found.group(1))


_DIAMETER_RE = re.compile(r'(\d+)"')


def _rpm(descriptions: tuple[str, ...]) -> float | None:
    found = _first_match(_RPM_RE, descriptions)
    if found is None:
        return None
    return int(found.group(1)) + _THIRDS.get(found.group(2) or "", 0)


def _first_match(
    pattern: re.Pattern[str], descriptions: tuple[str, ...]
) -> re.Match[str] | None:
    return next(
        (
            found
            for description in descriptions
            if (found := pattern.fullmatch(description)) is not None
        ),
        None,
    )


_RPM_RE = re.compile(r"(\d+)(?: ([⅓⅔]))? RPM")
_THIRDS = {"⅓": 1 / 3, "⅔": 2 / 3}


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


def _companies(value: Any) -> tuple[Company, ...]:
    found: list[Company] = []
    for item in as_array(value):
        company_document = as_object(item)
        company_id = company_document.get("id")
        # Discogs numbers a second company of one name: "Sound City (2)".
        name = _DISAMBIGUATION_RE.sub("", (company_document.get("name") or "").strip())
        role = (company_document.get("entity_type_name") or "").strip()
        if isinstance(company_id, int) and name and role:
            found.append(Company(discogs_id=company_id, name=name, role=role))
    return tuple(found)


def label_contact(label_document: dict[str, Any]) -> str | None:
    """The company's contact block, then where its description says it is,
    as a block of its own, so a reader of the first address finds the
    description's only where the contact names none. None where neither
    says anything."""
    blocks = [
        text.strip()
        for text in (
            label_document.get("contact_info"),
            described_place(label_document.get("profile")),
        )
        if isinstance(text, str) and text.strip()
    ]
    return "\n\n".join(blocks) or None


def described_place(profile: object) -> str | None:
    """Where a description says the company is, from the first sentence
    that says so: "located at 178 7th Avenue South in Greenwich Village, New
    York City" is "178 7th Avenue South, Greenwich Village, New York City".
    Only a place after such a phrase is read, because a description names
    places for other reasons too, as a genre, an artist or a history."""
    if not isinstance(profile, str):
        return None
    text = _MARKUP_RE.sub("", profile)
    for sentence in _SENTENCE_RE.split(" ".join(text.split())):
        found = _LOCATED_RE.search(sentence)
        if found is None:
            continue
        place = _CLAUSE_RE.split(found.group(1).rstrip("."), maxsplit=1)[0]
        parts = [
            part.strip()
            for part in place.replace(" in ", ", ").split(",")
            if part.strip() and not _DESCRIPTIVE_RE.match(part.strip())
        ]
        if parts:
            return ", ".join(parts)
    return None


_MARKUP_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)")
"""Discogs's links, as "[a=Max Gordon]", and asides in parentheses."""

_SENTENCE_RE = re.compile(r"(?<=[.!?])(?<!\b[A-Z]\.)(?<!\b[A-Z][a-z]\.)\s+(?=[A-Z])")
"""A sentence ends at a stop before a capital, but not after an initial or
an abbreviation of one or two letters, as "St. Louis"."""
_LOCATED_RE = re.compile(
    r"\b(?:located (?:at|in)|based in|studios? in)\s+((?:\d+\w*\s+)*[A-Z].*)"
)
_CLAUSE_RE = re.compile(
    r"\s+(?:that|which|who|where|whose|owned|run|built|opened|founded|since|"
    r"from|between|during|and|with|for)\b|;"
)
_DESCRIPTIVE_RE = re.compile(r"(?:a|an|the)\s", re.I)
"""A part that describes rather than names, as "a suburb"."""
