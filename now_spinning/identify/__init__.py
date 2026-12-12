"""The identifier a process asks, built from its config. The service behind
it is named in its own module alone."""

from __future__ import annotations

from typing import Any

from ..config import IdentifyConfig, Secrets
from .acrcloud import AcrCloudIdentifier, parse_response
from .identification import Identification, Identifier


def build_identifier(config: IdentifyConfig, secrets: Secrets) -> Identifier:
    return AcrCloudIdentifier(
        config,
        secrets.acrcloud_access_key,
        secrets.acrcloud_access_secret,
        host=secrets.acrcloud_host,
    )


def identifications_in(raw: dict[str, Any]) -> tuple[Identification, ...]:
    """The identifications in a reply the identifier sent, as the journal
    records it."""
    return parse_response(raw)
