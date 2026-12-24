"""A failed gateway request in the kind cases names types only; no kind here."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import subprocess
import sys
import threading

import pytest

from tests.support.gateway_probe import PROBE, read_answer


SECRET = "sk-" + "Zq7" * 14


@pytest.fixture
def gateway():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = {
                "/ok": (200, '{"data": []}'),
                "/unavailable": (503, SECRET),
                "/not-json": (200, SECRET),
            }[self.path]
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:" + str(server.server_port)
    server.shutdown()
    server.server_close()


def probe(url, path, key=SECRET):
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.lower().endswith("_proxy")
    }
    return subprocess.run(
        (sys.executable, "-c", PROBE, url, path, "null", ""),
        input=key + "\n",
        env=environment,
        text=True,
        capture_output=True,
        timeout=30,
        check=True,
    )


def failure(result):
    with pytest.raises(RuntimeError) as raised:
        read_answer(result.stdout)
    for text in (result.stdout, result.stderr, str(raised.value)):
        assert SECRET not in text and "127.0.0.1" not in text
    return str(raised.value)


def test_an_answer_is_returned(gateway):
    answer = read_answer(probe(gateway, "/ok").stdout)
    assert answer == {"status": 200, "body": {"data": []}}


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/unavailable", "HTTPError, code 503, reason str"),
        ("/not-json", "JSONDecodeError, code None, reason None"),
    ],
)
def test_an_answer_that_fails_names_types_only(gateway, path, expected):
    assert failure(probe(gateway, path)) == "gateway request failed: " + expected


def test_a_refused_connection_is_told_apart():
    with socket.socket() as unused:
        # Bound and never listening, so the port refuses.
        unused.bind(("127.0.0.1", 0))
        result = probe("http://127.0.0.1:" + str(unused.getsockname()[1]), "/ok")
    assert failure(result) == (
        "gateway request failed: URLError, code None, reason ConnectionRefusedError"
    )


def test_a_key_a_header_refuses_is_not_printed(gateway):
    result = probe(gateway, "/ok", key=SECRET + "\rrest")
    assert failure(result).startswith("gateway request failed: ValueError,")
