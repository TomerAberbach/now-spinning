"""The credit roles Discogs lists, by heading, as scripts/data/credit_roles.py
last copied them from the credits list."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROLES_PATH = Path(__file__).parent / "roles.json"

INSTRUMENTS = "Instruments"
VOCALS = "Vocals"


@dataclass(frozen=True)
class CreditRole:
    name: str
    heading: str


def listed_role(role: str) -> CreditRole | None:
    """The role as the list spells it, found whatever its case, and None for a
    role the list lacks."""
    return _roles_by_name().get(role.casefold())


@cache
def _roles_by_name() -> dict[str, CreditRole]:
    listed = json.loads(ROLES_PATH.read_text(encoding="utf-8"))
    return {
        role["name"].casefold(): CreditRole(name=role["name"], heading=role["heading"])
        for role in listed["roles"]
    }
