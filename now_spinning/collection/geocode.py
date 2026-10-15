from __future__ import annotations

import re
from abc import ABC, abstractmethod

import httpx2

from ..files import as_array
from ..http import open_client
from .pacing import Pacer, RateLimit
from .places import Place


class Geocoder(ABC):
    @abstractmethod
    async def geocode(self, contact: str) -> Place | None:
        """None where nothing can be made of the block. Raises where the
        service could not answer, so the block is asked about again."""
        ...


class NominatimGeocoder(Geocoder):
    """A client per call, because a company is looked up once in the life of
    an install. One pacer across calls, because a block costs several
    queries and a release names several companies."""

    def __init__(
        self,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        pacer: Pacer | None = None,
    ):
        self._transport = transport
        self._pacer = pacer or Pacer(RATE_LIMIT)

    async def geocode(self, contact: str) -> Place | None:
        async with open_client(
            timeout_s=_TIMEOUT_S, transport=self._transport
        ) as client:
            for address in address_queries(contact):
                await self._pacer.wait_for_a_slot()
                place = await _geocode(client, address)
                if place is not None:
                    return place
            return None


RATE_LIMIT = RateLimit(min_request_interval_s=1.0)
"""Nominatim allows one request a second.
https://operations.osmfoundation.org/policies/nominatim/"""

_TIMEOUT_S = 15.0
"""Generous, because the answer is needed before the next side ends, not before the next
block of audio."""


def address_queries(contact: str) -> list[str]:
    """Most precise first: the lines from the first one with a digit, since a
    street address has a number and the company name above it does not, then
    the same with the street dropped, and so on. Only the first block of lines
    with an address in it is read, because a block a blank line divides off is
    another address, such as a warehouse's."""
    for block in re.split(r"\n\s*\n", contact.replace("\r", "")):
        lines = [
            line
            for raw in block.splitlines()
            if (line := raw.strip())
            and not _NOTE_RE.match(line)
            and not _CONTACT_RE.search(line)
            and not line.endswith(":")
        ]
        while lines and not any(character.isdigit() for character in lines[0]):
            lines.pop(0)
        if lines:
            lines = lines[:_ADDRESS_LINES]
            return [", ".join(lines[start:]) for start in range(len(lines))]
    return []


_NOTE_RE = re.compile(r"^[\[(].*[\])]$")
_CONTACT_RE = re.compile(
    r"@|\btel\b|\bfax\b|\bphone\b|^\+?[\d\s().-]{7,}$|^(https?://|www\.)", re.I
)

_ADDRESS_LINES = 5
"""Past this a contact block is phone numbers, opening hours and notes."""


async def _geocode(client: httpx2.AsyncClient, address: str) -> Place | None:
    response = await client.get(
        _NOMINATIM,
        params={"q": address, "format": "jsonv2", "limit": 1},
    )
    response.raise_for_status()
    found = as_array(response.json())
    if not found:
        return None
    try:
        first = dict(found[0])
        return Place(latitude=float(first["lat"]), longitude=float(first["lon"]))
    except (KeyError, TypeError, ValueError):
        return None


_NOMINATIM = "https://nominatim.openstreetmap.org/search"
