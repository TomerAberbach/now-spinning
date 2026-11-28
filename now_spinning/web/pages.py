from __future__ import annotations

import base64
import hashlib
import re
import secrets
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from .answers import refused

BUILT = Path(__file__).parent / "static"
"""Where the frontend is built to."""


def page_routes(built: Path = BUILT) -> list[BaseRoute]:
    """The frontend's files, and its one page under every other path, because
    the frontend routes between its pages itself. Added last."""
    index = built / "index.html"
    if not index.is_file():

        async def unbuilt(_: Request) -> Response:
            return refused(501, "the frontend is not built")

        return [Route("/{path:path}", unbuilt)]
    page = index.read_text(encoding="utf-8")
    scripts = _hashes_of_inline_scripts(page)
    files = {path.name: path for path in built.iterdir() if path.is_file()}

    async def at_root(request: Request) -> Response:
        name = request.path_params["path"]
        if name != index.name and (file := files.get(name)) is not None:
            return FileResponse(file)
        nonce = secrets.token_urlsafe(16)
        return Response(
            _with_nonce(page, nonce),
            media_type="text/html",
            headers={"Content-Security-Policy": _policy(scripts, nonce)},
        )

    return [
        Mount("/assets", _Assets(directory=built / "assets")),
        Route("/{path:path}", at_root),
    ]


class _Assets(StaticFiles):
    def file_response(self, *args: object, **kwargs: object) -> Response:
        response = super().file_response(*args, **kwargs)  # pyright: ignore[reportArgumentType]
        # A build names each after what it holds.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def _with_nonce(page: str, nonce: str) -> str:
    """With the nonce where React Aria reads the one for its styles."""
    return page.replace(
        "<head>", f'<head><meta property="csp-nonce" nonce="{nonce}"/>', 1
    )


def _policy(scripts: list[str], nonce: str) -> str:
    """Allows the page's own inline scripts by their hashes, and no others."""
    return "; ".join(
        (
            "default-src 'none'",
            " ".join(("script-src 'self'", *scripts)),
            f"style-src 'self' 'nonce-{nonce}'",
            "font-src 'self'",
            f"img-src 'self' blob: {_COVERS}",
            "connect-src 'self'",
            "manifest-src 'self'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


def _hashes_of_inline_scripts(page: str) -> list[str]:
    digests = (
        hashlib.sha256(script.encode()).digest()
        for script in _INLINE_SCRIPT.findall(page)
    )
    return [f"'sha256-{base64.b64encode(digest).decode()}'" for digest in digests]


_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL)
_COVERS = "https://i.discogs.com"
