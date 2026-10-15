"""How a distance is written: in miles or in kilometers."""

from __future__ import annotations

from enum import StrEnum


class Units(StrEnum):
    IMPERIAL = "imperial"
    METRIC = "metric"

    def text(self, km: float) -> str:
        """To a tenth while under ten: "0.8 miles", "412 kilometers"."""
        length = km / KM_PER_MILE if self is Units.IMPERIAL else km
        rounded = round(length, 1) if length < 10 else round(length)
        noun = "mile" if self is Units.IMPERIAL else "kilometer"
        return (
            f"{f'{rounded:,}'.removesuffix('.0')} {noun}{'' if rounded == 1 else 's'}"
        )


KM_PER_MILE = 1.609344
