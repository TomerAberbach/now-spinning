"""Copy GeoNames's cities of 100,000 people or more into
now_spinning/notify/eink/cities.json.

Usage:
    uv run python scripts/data/cities.py

GeoNames publishes the list under CC BY 4.0, which the file credits.
"""

from __future__ import annotations

import io
import json
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date

import httpx2

from now_spinning.http import USER_AGENT
from now_spinning.notify.eink.cities import CITIES_PATH

DUMP_URL = "https://download.geonames.org/export/dump"
LICENSE = "CC BY 4.0, https://creativecommons.org/licenses/by/4.0/"
MIN_POPULATION = 100_000


def main() -> int:
    cities = _cities(
        _fetch("cities15000.zip"),
        _names(_fetch("admin1CodesASCII.txt").decode(), key=0, name=1),
        _names(_fetch("countryInfo.txt").decode(), key=0, name=4),
    )
    _write_cities(cities)
    print(f"{len(cities)} cities written to {CITIES_PATH}")
    return 0


@dataclass(frozen=True)
class _City:
    name: str
    region: str
    country: str
    latitude: float
    longitude: float
    population: int


def _cities(
    archive: bytes, regions: dict[str, str], countries: dict[str, str]
) -> list[_City]:
    """Most populous first. A city that shares its name with another is told
    apart by its state in the US and by its country elsewhere."""
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        rows = zipped.read("cities15000.txt").decode().splitlines()
    cities: list[_City] = []
    for row in rows:
        fields = row.split("\t")
        population = int(fields[14] or 0)
        if population < MIN_POPULATION or fields[7] not in _WHOLE_CITIES:
            continue
        country_code = fields[8]
        cities.append(
            _City(
                name=_typeset_name(fields[1], fields[2]),
                region=regions.get(f"{country_code}.{fields[10]}", ""),
                country=countries.get(country_code, country_code),
                latitude=round(float(fields[4]), 4),
                longitude=round(float(fields[5]), 4),
                population=population,
            )
        )
    shared = Counter(city.name for city in cities)
    cities.sort(key=lambda city: -city.population)
    return [city if shared[city.name] == 1 else _told_apart(city) for city in cities]


_WHOLE_CITIES = {"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLA5", "PPLC", "PPLG"}
"""GeoNames's feature codes for a populated place, less the sections of a city,
such as a borough, and the places abandoned or destroyed."""


def _typeset_name(name: str, ascii_name: str) -> str:
    """The name as GeoNames spells it, where the panel's typefaces hold every
    letter: Latin-1 and Latin Extended-A."""
    return (
        name if all(ord(letter) <= _LATIN_EXTENDED_A for letter in name) else ascii_name
    )


_LATIN_EXTENDED_A = 0x17F


def _told_apart(city: _City) -> _City:
    where = city.region if city.country == "United States" else city.country
    return replace(city, name=f"{city.name}, {where}") if where else city


def _names(listing: str, *, key: int, name: int) -> dict[str, str]:
    names: dict[str, str] = {}
    for row in listing.splitlines():
        if row.startswith("#"):
            continue
        fields = row.split("\t")
        if len(fields) > max(key, name):
            names[fields[key]] = fields[name]
    return names


def _fetch(name: str) -> bytes:
    response = httpx2.get(
        f"{DUMP_URL}/{name}",
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=60,
    )
    response.raise_for_status()
    return response.content


def _write_cities(cities: list[_City]) -> None:
    """A city to a line, so a refresh diffs by city."""
    lines = ",\n".join(
        "    "
        + json.dumps(
            [city.name, city.latitude, city.longitude, city.population],
            ensure_ascii=False,
        )
        for city in cities
    )
    CITIES_PATH.write_text(
        "{\n"
        f'  "source": {json.dumps(DUMP_URL)},\n'
        f'  "license": {json.dumps(LICENSE)},\n'
        f'  "copied_on": "{date.today().isoformat()}",\n'
        f'  "cities": [\n{lines}\n  ]\n'
        "}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    sys.exit(main())
