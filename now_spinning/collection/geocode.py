from __future__ import annotations

import re
from abc import ABC, abstractmethod

import httpx2

from ..files import as_array, as_object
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
    the same with the street dropped, and so on while a query still has a
    comma or a digit in it, because a country or a word alone matches places
    anywhere. Only the first block of lines with an address in it is read, because a
    block a blank line divides off is another address, such as a
    warehouse's."""
    for block in re.split(r"\n\s*\n", contact.replace("\r", "")):
        lines = [
            _USA_RE.sub("USA", " ".join(line.split()))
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
            queries = (", ".join(lines[start:]) for start in range(len(lines)))
            return [query for query in queries if _PLACE_LIKE_RE.search(query)]
    return []


_NOTE_RE = re.compile(r"^[\[(].*[\])]$")
_CONTACT_RE = re.compile(
    r"@|\btel\b|\bfax\b|\bphone\b|^\+?[\d\s().-]{7,}$|^(https?://|www\.)"
    # A number from before all-digit dialling, as "IV 5-5066".
    r"|^[A-Z]{2} ?\d-\d{4}$",
    re.I,
)
_USA_RE = re.compile(r"\bU\.S\.A\.?(?!\w)")
_PLACE_LIKE_RE = re.compile(r"[,\d]")

_ADDRESS_LINES = 5
"""Past this a contact block is phone numbers, opening hours and notes."""


async def _geocode(client: httpx2.AsyncClient, address: str) -> Place | None:
    response = await client.get(
        _NOMINATIM,
        params={"q": address, "format": "jsonv2", "limit": 1, "addressdetails": 1},
    )
    response.raise_for_status()
    found = as_array(response.json())
    if not found:
        return None
    first = as_object(found[0])
    if not postcode_agrees(address, as_object(first.get("address")).get("postcode")):
        return None
    try:
        return Place(latitude=float(first["lat"]), longitude=float(first["lon"]))
    except (KeyError, TypeError, ValueError):
        return None


def postcode_agrees(address: str, postcode: object) -> bool:
    """Whether a place Nominatim found lies in the area of a five-digit
    postcode the address names, by its first three digits. Nominatim can
    match a street of the same name elsewhere in the state and ignore the
    postcode. A place with no postcode, or an address with none, agrees.
    The number that opens the street, as "10880 Wilshire Blvd", is a house
    number, so the first word of the address names no postcode where the
    rest of its part follows it."""
    street, _, rest = address.partition(",")
    words = street.split()
    unnumbered = words[1:] if len(words) > 1 else words
    named = [
        word
        for word in [*unnumbered, *rest.replace(",", " ").split()]
        if _POSTCODE_RE.fullmatch(word)
    ]
    if not named or not isinstance(postcode, str):
        return True
    return any(postcode.startswith(code[:3]) for code in named)


_POSTCODE_RE = re.compile(r"\d{5}")


_NOMINATIM = "https://nominatim.openstreetmap.org/search"
