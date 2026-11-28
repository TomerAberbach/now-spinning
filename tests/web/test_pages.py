import re
from pathlib import Path

import httpx2
import pytest
from starlette.applications import Starlette

from now_spinning.web.pages import page_routes
from tests.web.clients import client_of

PAGE = "<html><head><script>start()</script></head><body></body></html>"
HASH_OF_THE_SCRIPT = "'sha256-DIm7WJS6ZKDYe5qFLPy+h4JFI9Bol5QmYC57mt3Fb00='"


@pytest.fixture
def built(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app-abc.js").write_text("app()", encoding="utf-8")
    (tmp_path / "index.html").write_text(PAGE, encoding="utf-8")
    (tmp_path / "icon.svg").write_text("<svg/>", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("path", ["/", "/history", "/collection/1", "/index.html"])
async def test_every_page_is_the_frontends_one_page(built: Path, path: str) -> None:
    response = await got(built, path)

    assert response.headers["content-type"].startswith("text/html")
    assert "<script>start()</script>" in response.text


async def test_the_page_allows_its_own_inline_script_and_no_other(
    built: Path,
) -> None:
    policy = (await got(built, "/")).headers["content-security-policy"]

    [scripts] = re.findall(r"script-src ([^;]*)", policy)
    assert scripts == f"'self' {HASH_OF_THE_SCRIPT}"
    assert "unsafe" not in policy


async def test_each_page_has_a_nonce_of_its_own_for_styles(built: Path) -> None:
    first, second = await got(built, "/"), await got(built, "/")

    nonces = [
        re.findall(r'csp-nonce" nonce="([^"]+)"', response.text)[0]
        for response in (first, second)
    ]
    assert nonces[0] != nonces[1]
    assert f"'nonce-{nonces[0]}'" in first.headers["content-security-policy"]


async def test_a_file_beside_the_page_is_served(built: Path) -> None:
    assert (await got(built, "/icon.svg")).text == "<svg/>"


async def test_a_built_asset_is_kept_by_the_browser(built: Path) -> None:
    response = await got(built, "/assets/app-abc.js")

    assert "immutable" in response.headers["cache-control"]


async def test_an_asset_that_is_not_there_is_not_found(built: Path) -> None:
    assert (await got(built, "/assets/missing.js")).status_code == 404


@pytest.mark.parametrize(
    "path", ["/assets/%2e%2e/%2e%2e/secret", "/%2e%2e/secret", "/assets/..%2fsecret"]
)
async def test_a_file_outside_the_frontend_is_never_served(
    built: Path, path: str
) -> None:
    (built.parent / "secret").write_text("not for anyone", encoding="utf-8")
    (built / "secret").mkdir()

    response = await got(built, path)

    assert "not for anyone" not in response.text


async def test_an_unknown_api_path_is_not_the_page() -> None:
    async with client_of() as http:
        response = await http.get("/api/nothing")

    assert response.status_code == 404


async def test_a_frontend_that_is_not_built_says_so(tmp_path: Path) -> None:
    assert (await got(tmp_path, "/")).status_code == 501


async def got(built: Path, path: str) -> httpx2.Response:
    app = Starlette(routes=page_routes(built))
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app), base_url="http://localhost"
    ) as http:
        return await http.get(path)
