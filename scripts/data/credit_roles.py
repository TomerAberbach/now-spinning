"""Copy Discogs's credits list into now_spinning/facts/roles.json.

Usage:
    uv run python scripts/data/credit_roles.py [<saved.html>]

Where Discogs refuses the request, save the page from a browser and pass the
file.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import asdict
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

import httpx2

from now_spinning.facts.roles import ROLES_PATH, CreditRole
from now_spinning.http import USER_AGENT

CREDITS_LIST_URL = "https://www.discogs.com/help/creditslist"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("saved", nargs="?", type=Path, help="the page, saved")
    args = parser.parse_args()
    page = _read_page(args.saved)
    if page is None:
        return 1
    roles = parse_roles(page)
    if not roles:
        print("The page holds no credits table", file=sys.stderr)
        return 1
    _write_roles(roles)
    print(f"{len(roles)} roles written to {ROLES_PATH}")
    return 0


def parse_roles(page: str) -> list[CreditRole]:
    rows = _role_rows(page)
    heading = _heading_spellings(rows)
    roles = {
        name: CreditRole(name=name, heading=heading[listed_heading.casefold()])
        for name, listed_heading in rows
    }
    return sorted(roles.values(), key=lambda role: role.name.casefold())


def _role_rows(page: str) -> list[tuple[str, str]]:
    """A role's name and heading. The columns are Credit, Indexed?, Heading,
    then the subheading and notes."""
    table = _Table()
    table.feed(page)
    return [
        (row[0], row[2])
        for row in table.rows
        if len(row) >= 3 and row[0] and row[0] != "Credit"
    ]


def _heading_spellings(rows: list[tuple[str, str]]) -> dict[str, str]:
    """Casefolded heading to the spelling most of its roles have, since the list
    spells a few in lower case."""
    spellings = Counter(heading for _, heading in rows)
    return {
        spelling.casefold(): spelling
        for spelling, _ in reversed(spellings.most_common())
    }


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self.rows:
            self.rows[-1].append(" ".join("".join(self._cell).split()))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _read_page(saved: Path | None) -> str | None:
    if saved is not None:
        return saved.read_text(encoding="utf-8")
    response = httpx2.get(
        CREDITS_LIST_URL, headers={"User-Agent": USER_AGENT}, follow_redirects=True
    )
    if not response.is_success:
        print(
            f"Discogs answered {response.status_code}. Save {CREDITS_LIST_URL} "
            "from a browser and pass the file.",
            file=sys.stderr,
        )
        return None
    return response.text


def _write_roles(roles: list[CreditRole]) -> None:
    """A role to a line, so a refresh diffs by role."""
    lines = ",\n".join(
        f"    {json.dumps(asdict(role), ensure_ascii=False)}" for role in roles
    )
    ROLES_PATH.write_text(
        "{\n"
        f'  "source": {json.dumps(CREDITS_LIST_URL)},\n'
        f'  "copied_on": "{date.today().isoformat()}",\n'
        f'  "roles": [\n{lines}\n  ]\n'
        "}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    sys.exit(main())
