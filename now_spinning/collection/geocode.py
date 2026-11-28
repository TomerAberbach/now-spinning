from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

import httpx2

from ..files import as_array, as_object
from ..http import open_client
from ..place import Place
from .pacing import Pacer, RateLimit

if TYPE_CHECKING:
    from collections.abc import Mapping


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
    """Most precise first: the address from its street, then the street and
    the postcode alone, then the address with a part dropped from the front
    at a time while a query still has a comma or a digit in it, because a
    country or a word alone matches places anywhere. The address begins at
    the first line with a digit, since a street address has a number and
    the company name above it does not, or where no line has one, at the
    first line with a comma. Only the first block of lines with an address
    in it is read, because a block a blank line divides off is another
    address, such as a warehouse's."""
    for block in re.split(r"\n\s*\n", contact.replace("\r", "")):
        lines = [line for raw in block.splitlines() if (line := _address_line(raw))]
        parts = _address_parts(lines)
        if parts:
            return _queries(parts)
    return []


def _address_line(raw: str) -> str | None:
    """The line without notes in parentheses, or None where it is no part of
    an address: a note, a phone number, an email or web address, or a
    heading."""
    line = raw.strip()
    if (
        not line
        or _NOTE_RE.match(line)
        or _CONTACT_RE.search(line)
        or line.endswith(":")
        or _is_phone(line)
    ):
        return None
    line = _PARENTHESIZED_RE.sub(" ", line).replace(" - ", ", ")
    return _USA_RE.sub("USA", " ".join(line.split()).strip(", ")) or None


def _is_phone(line: str) -> bool:
    """Seven digits or more and no word, as "818 842-1855 (Studio)" or
    "+1 (609) LU9-8000", or a number from before all-digit dialling, as
    "IV 5-5066"."""
    if _OLD_EXCHANGE_RE.match(line):
        return True
    digits = sum(character.isdigit() for character in line)
    return digits >= 7 and not _WORD_RE.search(_PARENTHESIZED_RE.sub(" ", line))


_OLD_EXCHANGE_RE = re.compile(r"^[A-Z]{2} ?\d-\d{4}$", re.I)


def _address_parts(lines: list[str]) -> list[str]:
    """The comma-separated parts of the address's lines, without a suite or a
    post office box. A company's name ahead of the street on the street's
    line, as "Sony Music, 5152 Columbia Drive", is dropped."""
    start = next((at for at, line in enumerate(lines) if _has_digit(line)), None)
    if start is None:
        start = next(
            (at for at, line in enumerate(lines) if _names_a_place(line)), None
        )
    if start is None:
        return []
    parts = [
        part
        for line in lines[start : start + _ADDRESS_LINES]
        for part in (piece.strip() for piece in line.split(","))
        if part and not _UNIT_RE.match(part)
    ]
    first_line = len(lines[start].split(","))
    street = next(
        (at for at, part in enumerate(parts[:first_line]) if part[0].isdigit()), 0
    )
    if not any(_has_digit(part) for part in parts[:street]):
        parts = parts[street:]
    return parts


def _names_a_place(line: str) -> bool:
    """A line of two parts or more, as "Calabasas, CA", once a company's form
    is set aside, as the ", Inc." of "Acme Records, Inc."."""
    parts = [part.strip() for part in line.split(",")]
    return (
        len([part for part in parts if part and not _COMPANY_FORM_RE.match(part)]) > 1
    )


_COMPANY_FORM_RE = re.compile(
    r"^(inc|llc|ltd|limited|gmbh|ag|co|corp|corporation|s\.?a|b\.?v|plc)\.?$", re.I
)


def _queries(parts: list[str]) -> list[str]:
    queries = [", ".join(parts[start:]) for start in range(len(parts))]
    postcodes = _POSTCODE_RE.findall(", ".join(parts[1:]))
    if parts[0][0].isdigit() and postcodes and len(parts) > 2:
        queries.insert(1, f"{parts[0]}, {postcodes[-1]}")
    return [query for query in queries if _PLACE_LIKE_RE.search(query)]


def _has_digit(text: str) -> bool:
    return any(character.isdigit() for character in text)


_NOTE_RE = re.compile(r"^[\[(].*[\])]$")
_CONTACT_RE = re.compile(r"@|\btel\b|\bfax\b|\bphone\b|\bph\b|^(https?://|www\.)", re.I)
_PARENTHESIZED_RE = re.compile(r"\([^)]*\)")
_WORD_RE = re.compile(r"[^\W\d_]{3,}")
_UNIT_RE = re.compile(
    r"^(?:(?:suite|ste|unit|apt|floor|room|p\.? ?o\.? box)\b|#)", re.I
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
    if not place_agrees(address, as_object(first.get("address"))):
        return None
    try:
        return Place(latitude=float(first["lat"]), longitude=float(first["lon"]))
    except (KeyError, TypeError, ValueError):
        return None


def place_agrees(address: str, found: Mapping[str, object]) -> bool:
    """Whether a place Nominatim found, by the address details it gives, is
    where ``address`` is. Nominatim can match a street of the same name
    elsewhere in the state and ignore the postcode, so a place outside the
    area of a postcode the address names agrees only where the address
    names its town, suburb or neighbourhood, anything smaller than a city.
    The area is a five-digit postcode's first three digits, or a British
    postcode's district, the part before the space. A place with no
    postcode, or an address with none, agrees. The number that opens the
    street, as "10880 Wilshire Blvd", is a house number, so the first word
    of the address names no postcode where the rest of its part follows
    it."""
    postcode = found.get("postcode")
    street, _, rest = address.partition(",")
    words = street.split()
    unnumbered = words[1:] if len(words) > 1 else words
    named = {
        _area(word)
        for word in [*unnumbered, *rest.replace(",", " ").split()]
        if _POSTCODE_RE.fullmatch(word)
    } | set(_UK_POSTCODE_RE.findall(address))
    if not named or not isinstance(postcode, str):
        return True
    if _area(postcode) in named:
        return True
    # Past the street, which can be named after a town elsewhere.
    places = [part.strip().casefold() for part in address.split(",")[1:]]
    return any(
        isinstance(name, str)
        and any(
            part == name.casefold() or part.startswith(f"{name.casefold()} ")
            for part in places
        )
        for name in (found.get(field) for field in _LOCALITIES)
    )


_LOCALITIES = (
    "town",
    "village",
    "hamlet",
    "suburb",
    "city_district",
    "neighbourhood",
)
"""The address details that name a place smaller than a city, since the
city a street is in may run across many postcode areas."""


def _area(postcode: str) -> str:
    british = _UK_POSTCODE_RE.fullmatch(postcode.strip())
    return british.group(1) if british else postcode[:3]


_POSTCODE_RE = re.compile(r"\b\d{5}\b")
_UK_POSTCODE_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?) ?\d[A-Z]{2}\b")


_NOMINATIM = "https://nominatim.openstreetmap.org/search"
