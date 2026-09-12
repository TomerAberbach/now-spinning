"""What Discogs's documents mean: a release document, a listing entry and a
master, read into a :class:`~..release.Release`.

Everything Discogs-shaped is here: its disambiguation suffixes, its format
entries, its comma-joined roles, its zero for an unrated record, and its
tracklist positions and durations. Nothing here makes a request, and
matching against what comes out knows none of it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, cast

from ...files import as_array, as_object
from ..release import Company, Credit, Release, Track


class UnexpectedPayload(ValueError):
    """Discogs answered with a document this cannot read.

    Raised where a lenient reading would produce a plausible answer instead of
    no answer: a listing that is not a list of releases, or a listed release
    with no ID, both read leniently as a collection of nothing. That empty
    collection is then saved over the cache and swapped in as a successful
    pass, and every record goes unidentified until Discogs answers normally
    again, twice over, because the next startup loads the emptied cache.
    """


def required_listing(value: Any, field: str) -> list[Any]:
    """A JSON array as one; anything else as an error naming the field."""
    if not isinstance(value, list):
        raise UnexpectedPayload(f"{field} is {type(value).__name__}, not a list")
    return cast("list[Any]", value)


# -- tracklists ----------------------------------------------------------------

# Optional hours, then minutes and seconds: matches both "3:45" and "1:02:33".
_DURATION_RE = re.compile(r"^\s*(?:(\d+):)?(\d+):(\d{2})\s*$")


def parse_duration_ms(duration: str | None) -> int | None:
    """Parse a Discogs duration string ("3:45", "1:02:33") into milliseconds.

    Returns ``None`` for blank or unparseable values.
    """
    if not duration:
        return None
    text = duration.strip()
    if not text:
        return None

    match = _DURATION_RE.match(text)
    if not match:
        return None
    hours = int(match.group(1)) if match.group(1) else 0
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def build_tracks(raw_tracklist: list[dict[str, Any]]) -> tuple[Track, ...]:
    """Convert raw Discogs tracklist entries into :class:`Track` objects.

    Each entry exposes ``position``, ``title``, an optional ``duration``, any
    ``artists`` credited to the track itself and ``credits`` naming who
    played on it (the shape Discogs serves, also easy to build in examples).
    Headings and index tracks (blank position) are skipped.
    """
    tracks: list[Track] = []
    for entry in raw_tracklist:
        position = (entry.get("position") or "").strip()
        title = (entry.get("title") or "").strip()
        if not position:
            continue
        tracks.append(
            Track(
                position=position,
                title=title,
                duration_ms=parse_duration_ms(entry.get("duration")),
                artists=tuple(entry.get("artists") or ()),
                credits=tuple(entry.get("credits") or ()),
            )
        )
    return tuple(tracks)


# -- names ---------------------------------------------------------------------

# Discogs disambiguates same-named artists with a numeric suffix: "Couch (15)"
# is the 15th artist named Couch. Nothing outside Discogs knows that suffix, so
# it must not reach matching, search terms, or webhook payloads.
_DISAMBIGUATION_RE = re.compile(r"\s*\(\d+\)$")


def _normalize_artist(name: str) -> str:
    """Strip Discogs's same-name disambiguation suffix from each artist.

    "Couch (15)" -> "Couch"; applied per comma-separated credit.
    """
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
    """Who Discogs credits a track to, where it credits the track at all.

    Present on the records whose release credit misleads, a soundtrack or a
    compilation, and absent on a record by one artist, where the release
    credit is already right.
    """
    names = (as_object(a).get("name") or "" for a in as_array(track.get("artists")))
    return [_normalize_artist(name) for name in names if name]


def _raw_tracklist(release: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull the fields ``build_tracks`` consumes."""
    return [
        {
            "position": as_object(t).get("position", ""),
            "title": as_object(t).get("title", ""),
            "duration": as_object(t).get("duration", ""),
            "credits": _credits(as_object(t).get("extraartists")),
            "artists": _track_artists(as_object(t)),
        }
        for t in as_array(release.get("tracklist"))
    ]


def formats_are_vinyl(formats: Any) -> bool:
    """True when any of the listed formats is Vinyl.

    Collections mix formats (CD + LP of the same album); only vinyl can be
    on the turntable, and a CD entry brings digital-style tracklists (no
    sides, often no durations) that leave the timing model without what it
    depends on.
    """
    return any(as_object(f).get("name") == "Vinyl" for f in as_array(formats))


def _names(value: Any) -> tuple[str, ...]:
    """The strings of a JSON array of them, in order, without the blanks."""
    stripped = (item.strip() for item in as_array(value) if isinstance(item, str))
    return tuple(item for item in stripped if item)


def _added_at(item: dict[str, Any]) -> str | None:
    """When a listed record entered the collection, in UTC.

    Discogs answers in the offset the owner was in when they added it, so a
    record added abroad sorts among the ones added at home unless every
    moment is converted to one zone first.
    """
    added = item.get("date_added")
    if not isinstance(added, str):
        return None
    try:
        return datetime.fromisoformat(added).astimezone(UTC).isoformat()
    except ValueError:
        return None


def _rating(item: dict[str, Any]) -> int | None:
    """What the owner rated a listed record, where they rated it.

    Discogs answers 0 for a record nobody rated, which is a number that
    ranks below every real rating rather than beside them.
    """
    rating = item.get("rating")
    if not isinstance(rating, int) or not 1 <= rating <= 5:
        return None
    return rating


# A bracketed qualifier on a Discogs role: "Organ [Uncredited]", "Bass
# [Electric]". The one worth reading is the first, which marks a musician the
# sleeve does not name.
_ROLE_QUALIFIER_RE = re.compile(r"\s*\[([^\]]*)\]")


def _credits(value: Any) -> tuple[Credit, ...]:
    """The people a release or a track credits, one entry per role.

    Discogs joins several roles for one person with commas ("Bass, Vocals"),
    so they are split apart: a question about who played bass should not have
    to scan a string for it.
    """
    found: list[Credit] = []
    for entry in as_array(value):
        fields = as_object(entry)
        # The same-name suffix is Discogs bookkeeping, and a fact naming
        # "Mick Jones (2)" puts it on a panel someone reads.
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
    """The businesses a release names, and what each of them did."""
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
    """A Discogs year, where it is one. Zero is how it says it has none."""
    return value if isinstance(value, int) and value > 0 else None


def _country(release: dict[str, Any]) -> str | None:
    country = release.get("country")
    return country.strip() or None if isinstance(country, str) else None


def normalize_release(
    release: dict[str, Any],
    listed: dict[str, Any],
    master: dict[str, Any] | None = None,
) -> Release:
    """Convert one Discogs release document to our :class:`Release`.

    What the collection knows about the record comes from ``listed``, the
    entry that named it: the release document is the pressing, and when it
    was shelved and what its owner made of it are not properties of one.

    ``master`` is the master release Discogs groups every pressing of the
    recording under, which is the only place its own year is. Optional
    because a release may belong to no master, and because the year is worth
    one request rather than a fetch that fails without it.
    """
    original = _year((master or {}).get("year"))
    pressed = _year(release.get("year"))
    return Release(
        discogs_id=release["id"],
        title=release.get("title") or "",
        artist=_primary_artist(release),
        tracks=build_tracks(_raw_tracklist(release)),
        cover_image=_cover_image(release),
        genres=_names(release.get("genres")),
        styles=_names(release.get("styles")),
        date_added=_added_at(listed),
        rating=_rating(listed),
        year=pressed,
        # Held only where it says something the pressing year does not: a
        # master dated the same year as the pressing in front of it is the
        # original, and "recorded in 1977, pressed in 1977" is not a fact.
        original_year=original if original != pressed else None,
        country=_country(release),
        companies=_companies(release.get("companies")),
        credits=_credits(release.get("extraartists")),
    )
