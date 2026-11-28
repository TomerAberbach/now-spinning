from __future__ import annotations

from enum import StrEnum
from typing import TypeVar

from pydantic import BaseModel
from starlette.responses import Response


class Refusal(BaseModel):
    detail: str


def answered(model: BaseModel, *, status: int = 200) -> Response:
    return Response(
        model.model_dump_json(), status_code=status, media_type="application/json"
    )


def refused(status: int, detail: str) -> Response:
    return answered(Refusal(detail=detail), status=status)


class Unknown(Exception):
    """A request for something there is none of."""


_Name = TypeVar("_Name", bound=StrEnum)


def named(names: type[_Name], name: str) -> _Name:
    """Raises Unknown where ``names`` has no such name."""
    try:
        return names(name)
    except ValueError:
        raise Unknown("there is none of that name") from None
