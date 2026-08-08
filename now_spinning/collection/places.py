"""Where a company is, and how far that is from the turntable.

Discogs gives a release the companies that made it, and gives a company a
page with an address on it. Neither gives coordinates, so an address becomes
a point through a geocoder, and both answers are kept forever: a pressing
plant does not move, and a shelf of fifty records names about twenty of
them.

Two things keep this off the critical path. The lookup happens once per
company for the life of the install, and every failure is a company with no
place rather than an error: a fact that would have named a distance names
the plant instead, which is the sentence it would have said anyway.

The address is free text: several addresses, notes in brackets, a phone
number, an email, and a first line that is the company's name rather than
part of where it is. A geocoder answers nothing for all of that together,
so the block is cut down to the lines that are an address and tried from
the most precise to the least. A block nothing can be made of is a company
with no place.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx2

from .. import journal
from ..files import write_json
from ..http import OwnedClient
from ..journal import entries

_NOMINATIM = "https://nominatim.openstreetmap.org/search"

# Nominatim asks for one request a second and a user agent that identifies
# the caller. Both are conditions of use rather than performance tuning.
_USER_AGENT = "now-spinning (https://github.com/tomerab/now-spinning)"

# How much of a company's contact block can be an address. What follows is
# phone numbers, opening hours and notes.
_ADDRESS_LINES = 5

# A line that is a note rather than part of an address: "[Since 2017]",
# "(defunct)", "(contact info now obsolete)".
_NOTE_RE = re.compile(r"^[\[(].*[\])]$")
# A line that is how to reach them rather than where they are.
_CONTACT_RE = re.compile(r"@|\btel\b|\bfax\b|\bphone\b|^\+?[\d\s().-]{7,}$", re.I)

# Generous, because nothing waits on this: the answer is wanted before the
# next side of this record ends, not before the next block of audio.
_TIMEOUT_S = 15.0

_EARTH_RADIUS_KM = 6371.0088
_KM_PER_MILE = 1.609344


@dataclass(frozen=True)
class Place:
    """Where something is, and what the geocoder called it."""

    latitude: float
    longitude: float
    name: str


@dataclass(frozen=True)
class Home:
    """Where the turntable is."""

    latitude: float
    longitude: float


def miles_between(place: Place, home: Home) -> int:
    """Whole miles from a place to the turntable, over the great circle."""
    lat1, lon1, lat2, lon2 = map(
        math.radians, (home.latitude, home.longitude, place.latitude, place.longitude)
    )
    haversine = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    km = 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(haversine))
    return round(km / _KM_PER_MILE)


class PlaceBook:
    """Every company this install has looked up, and what it found.

    A company that was looked up and could not be placed is held as None
    rather than as a gap, so it is asked about once rather than at the end
    of every side.
    """

    def __init__(self, path: Path, places: dict[int, Place | None] | None = None):
        self._path = path
        self._places: dict[int, Place | None] = places or {}

    @classmethod
    def read(cls, path: Path) -> PlaceBook:
        """What the file holds, or an empty book where it holds nothing.

        A file that will not parse is an empty book rather than an error:
        the cost of losing it is the lookups again, and the cost of raising
        is a session that will not start.
        """
        try:
            payload: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return cls(path)
        places: dict[int, Place | None] = {}
        for key, value in dict(payload).items():
            try:
                places[int(key)] = None if value is None else Place(**dict(value))
            except (TypeError, ValueError):
                continue
        return cls(path, places)

    def known(self, company_id: int) -> bool:
        return company_id in self._places

    def get(self, company_id: int) -> Place | None:
        return self._places.get(company_id)

    def remember(self, company_id: int, place: Place | None) -> None:
        self._places[company_id] = place
        try:
            write_json(
                self._path,
                {
                    str(key): None if value is None else asdict(value)
                    for key, value in self._places.items()
                },
            )
        except OSError:
            # The lookup still stands for this session; the next one asks
            # again. A place nobody can write down must not cost a fact.
            pass


async def locate(company_id: int, name: str) -> Place | None:
    """Where a Discogs company is, from its page and a geocoder.

    Two requests, once ever per company for the life of the install, which
    is why this opens a client of its own rather than being handed one to
    hold across a session that will not use it again.

    Anything that goes wrong answers with no place, because the sentence
    this feeds has a version that names no distance and that version is
    what gets said instead.
    """
    owned = OwnedClient.opened(timeout_s=_TIMEOUT_S)
    try:
        for address in await _address(owned.client, company_id):
            place = await _geocode(owned.client, address, name)
            if place is not None:
                return place
        journal.write(entries.PlaceUnresolved(company=name))
        return None
    finally:
        await owned.aclose()


def address_queries(contact: str) -> list[str]:
    """The address lines of a contact block, most precise query first.

    Two things have to go or the geocoder answers nothing for the whole
    string: the notes and phone numbers, and the leading line that names
    the company rather than a place. A street address always carries a
    number, so leading lines without one are dropped until one does.

    The broader queries are what is left after dropping the street, then
    the one after it. A plant whose street is not on the map is still in a
    town that is, and a town is a good enough answer for "how far off".
    """
    lines = [
        line
        for raw in contact.splitlines()
        if (line := raw.strip())
        and not _NOTE_RE.match(line)
        and not _CONTACT_RE.search(line)
    ][:_ADDRESS_LINES]
    while lines and not any(character.isdigit() for character in lines[0]):
        lines.pop(0)
    return [", ".join(lines[start:]) for start in range(len(lines)) if lines[start:]]


async def _address(client: httpx2.AsyncClient, company_id: int) -> list[str]:
    try:
        response = await client.get(
            f"https://api.discogs.com/labels/{company_id}",
            headers={"User-Agent": _USER_AGENT},
        )
        response.raise_for_status()
        contact = dict(response.json()).get("contact_info")
    except (httpx2.HTTPError, ValueError, TypeError):
        return []
    if not isinstance(contact, str):
        return []
    return address_queries(contact)


async def _geocode(client: httpx2.AsyncClient, address: str, name: str) -> Place | None:
    try:
        response = await client.get(
            _NOMINATIM,
            params={"q": address, "format": "jsonv2", "limit": 1},
            headers={"User-Agent": _USER_AGENT},
        )
        response.raise_for_status()
        found = list(response.json())
    except (httpx2.HTTPError, ValueError, TypeError):
        return None
    if not found:
        return None
    try:
        first = dict(found[0])
        return Place(
            latitude=float(first["lat"]), longitude=float(first["lon"]), name=name
        )
    except (KeyError, TypeError, ValueError):
        return None
