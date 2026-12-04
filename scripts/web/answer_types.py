"""Generate the frontend's types from what the web app answers.

Usage:
    uv run python scripts/web/answer_types.py [--check]
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from now_spinning.files import as_array, as_object
from now_spinning.live_state import LiveState
from now_spinning.web.answers import Refusal
from now_spinning.web.collection import CollectionAnswer, ReleaseAnswer
from now_spinning.web.history import HistoryAnswer
from now_spinning.web.stats import (
    ConnectionsAnswer,
    OriginsAnswer,
    RangeAnswer,
    TracesAnswer,
)
from now_spinning.web.suggestions import SuggestionsAnswer

ANSWERS = (
    LiveState,
    Refusal,
    CollectionAnswer,
    ReleaseAnswer,
    HistoryAnswer,
    SuggestionsAnswer,
    RangeAnswer,
    ConnectionsAnswer,
    OriginsAnswer,
    TracesAnswer,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="report instead of rewriting"
    )
    args = parser.parse_args()

    types = _types(_schema())
    if not args.check:
        TYPES_PATH.write_text(types, encoding="utf-8")
        return 0
    if TYPES_PATH.read_text(encoding="utf-8") != types:
        print(
            f"{TYPES_PATH} is out of date. Run uv run python {sys.argv[0]}.",
            file=sys.stderr,
        )
        return 1
    return 0


WEB = Path(__file__).parents[2] / "web"
TYPES_PATH = WEB / "app" / "api" / "answers.ts"


def _types(schema: str) -> str:
    return subprocess.run(
        [
            "pnpm",
            "exec",
            "json2ts",
            "--unreachableDefinitions",
            "--no-additionalProperties",
        ],
        cwd=WEB,
        input=schema,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=True,
    ).stdout


def _schema() -> str:
    _, schema = TypeAdapter.json_schemas(
        [(answer, "serialization", TypeAdapter(answer)) for answer in ANSWERS]
    )
    definitions = schema["$defs"]
    for definition in definitions.values():
        _tidy(definition)
    return json.dumps(
        {
            "title": "Answers",
            "type": "object",
            "additionalProperties": False,
            "$defs": definitions,
        }
    )


def _tidy(node: Any) -> None:
    """Drops the titles, which would each become a type of their own, and what a
    default makes optional: an answer always holds every field."""
    for item in as_array(node):
        _tidy(item)
    fields = as_object(node)
    if isinstance(fields.get("title"), str):
        del fields["title"]
    fields.pop("default", None)
    properties = as_object(fields.get("properties"))
    if properties:
        fields["required"] = list(properties)
        fields["additionalProperties"] = False
    for value in (properties or fields).values():
        _tidy(value)


if __name__ == "__main__":
    sys.exit(main())
