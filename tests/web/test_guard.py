import httpx2
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import ASGIApp

from now_spinning.web.guard import Guard

HOSTS = ("turntable.local", "localhost")


@pytest.mark.parametrize(
    "host",
    [
        "turntable.local",
        "turntable.local:8080",
        "Turntable.LOCAL",
        "turntable.local.",
        "192.168.4.65:8080",
        "[fe80::1]:8080",
    ],
)
async def test_a_request_addressed_to_this_machine_is_answered(host: str) -> None:
    response = await requested("GET", {"Host": host})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "turntable.local.evil.example",
        "evil.example@turntable.local",
        "turntable.local:port",
        "turntable.local/evil",
        "",
    ],
)
async def test_a_request_addressed_to_another_name_is_refused(host: str) -> None:
    response = await requested("GET", {"Host": host})

    assert response.status_code == 421


async def test_a_request_addressed_to_two_names_is_refused() -> None:
    response = await requested(
        "GET", [("Host", "turntable.local"), ("Host", "evil.example")]
    )

    assert response.status_code == 421


@pytest.mark.parametrize(
    "client", ["127.0.0.1", "192.168.4.20", "10.0.0.8", "169.254.1.1"]
)
async def test_a_client_on_the_network_is_answered(client: str) -> None:
    response = await requested("GET", {"Host": "localhost"}, client=client)

    assert response.status_code == 200


@pytest.mark.parametrize("client", ["8.8.8.8", "2600::1", "not an address"])
async def test_a_client_beyond_the_network_is_refused(client: str) -> None:
    response = await requested("GET", {"Host": "localhost"}, client=client)

    assert response.status_code == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://turntable.local:8080"},
        {"Sec-Fetch-Site": "same-origin"},
        {},
    ],
    ids=["its own origin", "its own site", "no browser"],
)
async def test_a_change_from_the_app_itself_is_answered(
    headers: dict[str, str],
) -> None:
    response = await requested("POST", {"Host": "turntable.local:8080", **headers})

    assert response.status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "http://turntable.local:9090"},
        {"Origin": "null"},
        {"Origin": "http://["},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "none"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://turntable.local:8080"},
    ],
)
async def test_a_change_from_another_origin_is_refused(
    method: str, headers: dict[str, str]
) -> None:
    response = await requested(method, {"Host": "turntable.local:8080", **headers})

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("method", "headers", "client"),
    [
        ("GET", {"Host": "localhost"}, "8.8.8.8"),
        ("GET", {"Host": "evil.example"}, "192.168.4.20"),
        (
            "POST",
            {"Host": "localhost", "Origin": "http://evil.example"},
            "192.168.4.20",
        ),
    ],
    ids=["beyond the network", "another name", "another origin"],
)
async def test_a_refusal_answers_its_reason_as_json(
    method: str, headers: dict[str, str], client: str
) -> None:
    response = await requested(method, headers, client=client)

    assert response.json()["detail"]


@pytest.mark.parametrize("host", ["turntable.local", "evil.example"])
async def test_every_answer_shuts_other_origins_out(host: str) -> None:
    response = await requested("GET", {"Host": host})

    assert "access-control-allow-origin" not in response.headers
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert "default-src 'none'" in response.headers["content-security-policy"]


async def requested(
    method: str,
    headers: dict[str, str] | list[tuple[str, str]],
    *,
    client: str = "192.168.4.20",
) -> httpx2.Response:
    transport = httpx2.ASGITransport(guarded(), client=(client, 50_000))
    async with httpx2.AsyncClient(transport=transport) as http:
        return await http.request(method, "http://placeholder/", headers=headers)


def guarded() -> ASGIApp:
    return Guard(PlainTextResponse("ok"), hosts=HOSTS)


async def test_an_answer_to_an_error_shuts_other_origins_out() -> None:
    async def failing(*_: object) -> None:
        raise RuntimeError

    app = Guard(
        Starlette(routes=[Route("/", failing)]),
        hosts=HOSTS,
    )
    transport = httpx2.ASGITransport(
        app, client=("192.168.4.20", 50_000), raise_app_exceptions=False
    )
    async with httpx2.AsyncClient(transport=transport) as http:
        response = await http.get("http://localhost/")

    assert response.status_code == 500
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
