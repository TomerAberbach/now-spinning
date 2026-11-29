import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx2


def test_the_web_process_streams_and_stops_while_a_client_is_streaming(
    tmp_path: Path,
) -> None:
    with serving(tmp_path) as (process, url):
        with httpx2.stream("GET", f"{url}/api/live") as response:
            lines = response.iter_lines()
            first = next(lines)
            process.send_signal(signal.SIGTERM)

            assert process.wait(timeout=10) in (0, -signal.SIGTERM)
        assert json.loads(first.removeprefix("data: ")) is None


def test_the_web_process_refuses_another_host(tmp_path: Path) -> None:
    with serving(tmp_path) as (_, url):
        response = httpx2.get(f"{url}/api/live", headers={"Host": "evil.example"})

    assert response.status_code == 421


def test_a_connection_idle_for_longer_than_a_browsers_pause_is_kept(
    tmp_path: Path,
) -> None:
    with (
        serving(tmp_path) as (_, url),
        socket.create_connection(("127.0.0.1", urlsplit(url).port or 0)) as client,
    ):
        client.settimeout(5)
        request = f"HEAD / HTTP/1.1\r\nHost: {urlsplit(url).netloc}\r\n\r\n".encode()
        client.sendall(request)
        assert client.recv(4096).startswith(b"HTTP/1.1")

        time.sleep(6)
        client.sendall(request)

        assert client.recv(4096).startswith(b"HTTP/1.1")


def test_a_taken_port_ends_the_web_process_with_an_error(tmp_path: Path) -> None:
    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen()
        process = started(tmp_path, taken.getsockname()[1])

        assert process.wait(timeout=20) == 1


@contextmanager
def serving(directory: Path) -> Generator[tuple[subprocess.Popen[bytes], str]]:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    process = started(directory, port)
    try:
        wait_until_listening(process, port)
        yield process, f"http://127.0.0.1:{port}"
    finally:
        process.kill()
        process.wait()


def started(directory: Path, port: int) -> subprocess.Popen[bytes]:
    config_path = directory / "config.toml"
    config_path.write_text(f"[web]\nenabled = true\nport = {port}\n", encoding="utf-8")
    return subprocess.Popen(
        [sys.executable, "-m", "now_spinning", "-c", str(config_path), "web"],
        env=os.environ,
    )


def wait_until_listening(process: subprocess.Popen[bytes], port: int) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and process.poll() is None:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise AssertionError("the web process never listened")


def test_a_client_that_asks_for_nothing_is_closed(tmp_path: Path) -> None:
    with serving(tmp_path) as (_, url):
        with connected_to(url) as silent:
            silent.settimeout(10)

            assert silent.recv(1) == b""


def test_a_client_past_its_share_of_connections_is_closed(tmp_path: Path) -> None:
    with serving(tmp_path) as (_, url), contextlib.ExitStack() as held:
        for _ in range(16):
            # Answered, so it is held whenever the server gets to it, and no
            # longer one the server closes for asking nothing.
            assert asked_to_stream(held.enter_context(connected_to(url))) != b""

        past_its_share = held.enter_context(connected_to(url))

        assert asked_to_stream(past_its_share) == b""


def asked_to_stream(connection: socket.socket) -> bytes:
    """The start of the answer, empty where the connection is closed instead."""
    connection.settimeout(30)
    try:
        connection.sendall(b"GET /api/live HTTP/1.1\r\nHost: localhost\r\n\r\n")
        return connection.recv(1024)
    except ConnectionError:
        return b""


def connected_to(url: str) -> socket.socket:
    parts = urlsplit(url)
    assert parts.hostname is not None and parts.port is not None
    return socket.create_connection((parts.hostname, parts.port))
