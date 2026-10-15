"""How a distance is written: in miles or in kilometers."""

from __future__ import annotations

from enum import StrEnum


class Units(StrEnum):
    IMPERIAL = "imperial"
    METRIC = "metric"

    def text(self, km: float) -> str:
        """To a tenth while under ten: "0.8 miles", "412 kilometers"."""
        noun, km_in_one = _UNITS[self]
        length = km / km_in_one
        rounded = round(length, 1) if length < 10 else round(length)
        number = f"{rounded:,}".removesuffix(".0")
        return f"{number} {noun}" if rounded == 1 else f"{number} {noun}s"


_UNITS = {Units.IMPERIAL: ("mile", 1.609344), Units.METRIC: ("kilometer", 1.0)}
"""Each unit's noun, and the kilometers in one."""
