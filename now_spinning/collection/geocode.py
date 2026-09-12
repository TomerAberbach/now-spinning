"""An address, as a point on the map.

Nominatim asks for one request a second and a user agent that names the
caller. The second is :data:`now_spinning.http.USER_AGENT`, which every
client opened here sends already.

The address is free text: several addresses, notes in brackets, a phone
number, an email, and a first line that is the company's name rather than
part of where it is. A geocoder answers nothing for all of that together,
so the block is cut down to the lines that are an address and tried from
the most precise to the least. A block nothing can be made of is a company
with no place.

Every failure answers no place rather than raising, because the sentence
this feeds has a version that names no distance and that version is what
gets said instead.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod

import httpx2

from ..http import OwnedClient
from .places import Place

_NOMINATIM = "https://nominatim.openstreetmap.org/search"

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


class Geocoder(ABC):
    """Whatever turns a contact block into a point."""

    @abstractmethod
    async def geocode(self, contact: str) -> Place | None:
        """Where the address in a contact block is, or None where nothing
        can be made of it."""
        ...


class Nominatim(Geocoder):
    """The OpenStreetMap geocoder.

    A client of its own per call rather than one held across a session,
    because a company is looked up once ever for the life of the install.
    """

    async def geocode(self, contact: str) -> Place | None:
        owned = OwnedClient.opened(timeout_s=_TIMEOUT_S)
        try:
            for address in address_queries(contact):
                place = await _geocode(owned.client, address)
                if place is not None:
                    return place
            return None
        finally:
            await owned.aclose()


def address_queries(contact: str) -> list[str]:
    """The address lines of a contact block, most precise query first.

    Two things have to go or the geocoder answers nothing for the whole
    string: the notes and phone numbers, and the leading line that names
    the company rather than a place. A street address always contains a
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


async def _geocode(client: httpx2.AsyncClient, address: str) -> Place | None:
    try:
        response = await client.get(
            _NOMINATIM,
            params={"q": address, "format": "jsonv2", "limit": 1},
        )
        response.raise_for_status()
        found = list(response.json())
    except (httpx2.HTTPError, ValueError, TypeError):
        return None
    if not found:
        return None
    try:
        first = dict(found[0])
        return Place(latitude=float(first["lat"]), longitude=float(first["lon"]))
    except (KeyError, TypeError, ValueError):
        return None
