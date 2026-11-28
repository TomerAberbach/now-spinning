"""Write the JSON schema of everything the web app answers, which the frontend's
types are generated from. scripts/web-types runs it."""

import json
import sys
from typing import Any

from pydantic import TypeAdapter

from now_spinning.files import as_array, as_object
from now_spinning.live_state import LiveState
from now_spinning.web.answers import Refusal
from now_spinning.web.changes import Queued, Renewing, Shown, Unqueued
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
    Shown,
    Queued,
    Unqueued,
    Renewing,
    CollectionAnswer,
    ReleaseAnswer,
    HistoryAnswer,
    SuggestionsAnswer,
    RangeAnswer,
    ConnectionsAnswer,
    OriginsAnswer,
    TracesAnswer,
)


def main() -> None:
    _, schema = TypeAdapter.json_schemas(
        [(answer, "serialization", TypeAdapter(answer)) for answer in ANSWERS]
    )
    definitions = schema["$defs"]
    for definition in definitions.values():
        _tidy(definition)
    json.dump(
        {
            "title": "Answers",
            "type": "object",
            "additionalProperties": False,
            "$defs": definitions,
        },
        sys.stdout,
        indent=2,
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
    main()
