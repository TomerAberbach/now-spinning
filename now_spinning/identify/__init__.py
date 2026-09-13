"""The identifier a process asks, built from its config. The service behind
it is named in its own module alone."""

from __future__ import annotations

from ..config import IdentifyConfig, Secrets
from .acrcloud import AcrCloudIdentifier
from .identification import Identifier


def build_identifier(config: IdentifyConfig, secrets: Secrets) -> Identifier:
    return AcrCloudIdentifier(
        config,
        secrets.acr_access_key,
        secrets.acr_access_secret,
        host=secrets.acr_host,
    )
