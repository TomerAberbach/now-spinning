from __future__ import annotations

import re
from abc import ABC, abstractmethod

import httpx2

from ..http import OwnedClient
from .places import Place

_NOMINATIM = "https://nominatim.openstreetmap.org/search"

# Past this a contact block is phone numbers, opening hours and notes.
_ADDRESS_LINES = 5

_NOTE_RE = re.compile(r"^[\[(].*[\])]$")
_CONTACT_RE = re.compile(r"@|\btel\b|\bfax\b|\bphone\b|^\+?[\d\s().-]{7,}$", re.I)

# Generous, because the answer is needed before the next side ends, not before
# the next block of audio.
_TIMEOUT_S = 15.0


class Geocoder(ABC):
    @abstractmethod
    async def geocode(self, contact: str) -> Place | None:
        """None where nothing can be made of the block. Never raises."""
        ...


class NominatimGeocoder(Geocoder):
    """A client per call, because a company is looked up once in the life of
    an install."""

    async def geocode(self, contact: str) -> Place | None:
        owned_client = OwnedClient.opened(timeout_s=_TIMEOUT_S)
        try:
            for address in address_queries(contact):
                place = await _geocode(owned_client.client, address)
                if place is not None:
                    return place
            return None
        finally:
            await owned_client.aclose()


def address_queries(contact: str) -> list[str]:
    """Most precise first: the lines from the first one with a digit, since a
    street address has a number and the company name above it does not, then
    the same with the street dropped, and so on."""
    lines = [
        line
        for raw in contact.splitlines()
        if (line := raw.strip())
        and not _NOTE_RE.match(line)
        and not _CONTACT_RE.search(line)
    ]
    while lines and not any(character.isdigit() for character in lines[0]):
        lines.pop(0)
    lines = lines[:_ADDRESS_LINES]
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
