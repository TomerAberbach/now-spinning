"""Copy Natural Earth's land and country borders into
now_spinning/notify/eink/land.json.

Usage:
    uv run python scripts/data/land.py

Natural Earth is in the public domain. Coordinates are kept in tenths of a
degree, a few pixels on a map of a continent.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import date
from typing import Any

import httpx2

from now_spinning.http import USER_AGENT
from now_spinning.notify.eink.land import LAND_PATH, STEPS_PER_DEGREE

SOURCE_URL = "https://github.com/nvkelso/natural-earth-vector/tree/v5.1.2/geojson"
_RAW_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson"
)


def main() -> int:
    land = _lines(_fetch("ne_50m_land"), closed=True)
    borders = _lines(_fetch("ne_50m_admin_0_boundary_lines_land"), closed=False)
    _write(land, borders)
    print(
        f"{len(land)} land outlines and {len(borders)} borders written to {LAND_PATH}"
    )
    return 0


def _fetch(name: str) -> dict[str, Any]:
    response = httpx2.get(
        f"{_RAW_URL}/{name}.geojson",
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def _lines(collection: dict[str, Any], *, closed: bool) -> list[list[int]]:
    """Each line as a flat run of longitude, latitude pairs in steps, with the
    points a step rounds together dropped. An outline is left out once too
    few points are left to enclose anything."""
    least = 3 if closed else 2
    lines: list[list[int]] = []
    for line in _each_line(collection):
        stepped: list[int] = []
        for longitude, latitude in line:
            point = [
                round(longitude * STEPS_PER_DEGREE),
                round(latitude * STEPS_PER_DEGREE),
            ]
            if stepped[-2:] != point:
                stepped += point
        if len(stepped) >= 2 * least:
            lines.append(stepped)
    return lines


def _each_line(collection: dict[str, Any]) -> Iterator[list[list[float]]]:
    """A polygon's outer ring, leaving its holes, which are lakes."""
    for feature in collection["features"]:
        geometry = feature["geometry"]
        coordinates = geometry["coordinates"]
        match geometry["type"]:
            case "Polygon":
                yield coordinates[0]
            case "MultiPolygon":
                yield from (polygon[0] for polygon in coordinates)
            case "LineString":
                yield coordinates
            case "MultiLineString":
                yield from coordinates
            case other:
                raise ValueError(f"a {other} is neither a polygon nor a line")


def _write(land: list[list[int]], borders: list[list[int]]) -> None:
    """An outline to a line, so a refresh diffs by outline."""

    def rows(lines: list[list[int]]) -> str:
        return ",\n".join(
            f"    {json.dumps(line, separators=(',', ':'))}" for line in lines
        )

    LAND_PATH.write_text(
        "{\n"
        f'  "source": {json.dumps(SOURCE_URL)},\n'
        '  "license": "Public domain",\n'
        f'  "copied_on": "{date.today().isoformat()}",\n'
        f'  "land": [\n{rows(land)}\n  ],\n'
        f'  "borders": [\n{rows(borders)}\n  ]\n'
        "}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    sys.exit(main())
