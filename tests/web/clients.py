from typing import Any

import httpx2

from now_spinning.config import Config
from now_spinning.web.app import build_app


def client_of(**config: Any) -> httpx2.AsyncClient:
    """A client of the web app over an install configured so."""
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(build_app(Config(**config))),
        base_url="http://localhost",
    )
