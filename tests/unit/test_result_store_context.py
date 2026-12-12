"""A result store is told which server, and which sign-in, the turn uses.

Cases: tests/unit/result-store-context-cases.md (RSC-01 to RSC-06). The tool server is a
separate process started by the runtime, so it never holds the sign-in's token: it reaches
the server through the turn's own relay, with the one-turn token the runtime already has.
"""

import http.client
import json
import os
import socket
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError

import pytest

from components.cli import (
    coding,
    knowledge_access,
    knowledge_serve,
    opencode_adapter,
    result_store,
    usage_relay,
)
from components.cli.credential_profile import Credential, default_path, opened
from tests.unit.test_knowledge_serve import settings as runtime_settings
from tests.unit.test_cli_project_profile import code, command, connected, runtime  # noqa: F401


@pytest.fixture(autouse=True)
def fresh():
    result_store.reset()
    yield
    result_store.reset()


def store_url_of(call):
    config = json.loads(call[1]["env"]["OPENCODE_CONFIG_CONTENT"])
    servers = config["mcp"]["servers"]
    argv = next(iter(servers.values()))["command"]
    return argv[argv.index("--store-url") + 1] if "--store-url" in argv else None, argv


def ask(url, token, path="/api/ext/demo/ping"):
    request = urllib.request.Request(
        url + path, method="GET",
        headers={"Authorization": "Bearer " + token},
    )
    return urllib.request.urlopen(request, timeout=5)


def turn_with_store(monkeypatch, connected, runtime, tmp_path, seen):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: True)

    def turn(command, **options):
        seen.append((command, options))
        url, _ = store_url_of(seen[-1])
        token = options["env"]["KEEPLANE_RUNTIME_GRANT"]
        seen.append(("reached", url, token))
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0


# RSC-01 The tool server is pointed at the turn's relay, and the token of the sign-in is
# nowhere in its command line or environment.
def test_rsc_01_relay_address_and_no_token_in_argv_or_env(
    connected, runtime, monkeypatch, tmp_path  # noqa: F811
):
    seen = []
    turn_with_store(monkeypatch, connected, runtime, tmp_path, seen)
    url, argv = store_url_of(seen[0])
    assert url.startswith("http://127.0.0.1:") and url.endswith("/keeplane-server")
    everything = json.dumps([argv, seen[0][1]["env"]])
    assert connected.access not in everything and connected.refresh not in everything


# RSC-02 The relay sends a store's call to the server of the profile used, with that
# sign-in, and only under /api/ext/.
def test_rsc_02_the_turns_profile_server_gets_the_call(
    connected, runtime, monkeypatch, tmp_path  # noqa: F811
):
    monkeypatch.setattr(coding, "store_installed", lambda: True)
    answers = {}

    def turn(command, **options):
        url, _ = store_url_of((command, options))
        token = options["env"]["KEEPLANE_RUNTIME_GRANT"]
        with ask(url, token) as done:
            answers["ok"] = done.status
        for path in ("/api/runtime/session", "/api/ext/../runtime/session", "/api/ext/%2e%2e/x"):
            with pytest.raises(HTTPError) as caught:
                ask(url, token, path)
            answers[path] = caught.value.code
        with pytest.raises(HTTPError) as caught:
            ask(url, "not-the-turn-token")
        answers["bad"] = caught.value.code
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0
    assert answers["ok"] == 200
    assert answers["bad"] == 403
    assert all(answers[p] == 404 for p in answers if p.startswith("/api/"))
    reached = [c for c in connected.calls if c[1] == "/api/ext/demo/ping"]
    assert len(reached) == 1
    assert reached[0][2]["Authorization"] == "Bearer " + connected.access


# RSC-03 With no store installed nothing is added: no route, no argument.
def test_rsc_03_no_store_no_change(connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: False)
    seen = []

    def turn(command, **options):
        seen.append((command, options))
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0
    assert store_url_of(seen[0])[0] is None


# RSC-03b With a store installed and the tool-result cache off, the tool server gets no store
# address: it keeps no answers, so it never asks a store.
def test_rsc_03b_store_installed_cache_off_no_address(connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: True)
    seen = []

    def turn(command, **options):
        seen.append((command, options))
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory, "--no-result-cache") == 0
    assert store_url_of(seen[0])[0] is None


# RSC-04 Signed out: no turn runs, the runtime is never started, no runtime setting holds the
# relay address argument, and nothing is configured.
def test_rsc_04_signed_out_configures_nothing(connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: True)
    configured, started, adapted = [], [], []
    monkeypatch.setattr(result_store, "configure", lambda *a: configured.append(a))
    monkeypatch.setattr(opencode_adapter, "coding_turn", lambda *a, **k: started.append((a, k)))
    original = opencode_adapter.run
    monkeypatch.setattr(
        opencode_adapter, "run", lambda *a, **k: adapted.append(k) or original(*a, **k)
    )
    assert command(monkeypatch, connected, "logout") == 0
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) != 0
    assert started == [] and adapted == [] and configured == []
    assert not any("--store-url" in json.dumps(k) for _, k in started)


# RSC-05 The tool server turns the address and the one-turn token into the store's context,
# and takes the token out of its environment.
def test_rsc_05_tool_server_configures_the_store(monkeypatch):
    configured = []
    monkeypatch.setattr(result_store, "configure", lambda *a: configured.append(a))
    monkeypatch.setenv("KEEPLANE_RUNTIME_GRANT", "one-turn-token")
    knowledge_serve.configure_store("http://127.0.0.1:4321/keeplane-server")
    assert "KEEPLANE_RUNTIME_GRANT" not in os.environ
    url, token = configured[0]
    assert url == "http://127.0.0.1:4321/keeplane-server" and token() == "one-turn-token"
    real = result_store.StoreContext(url, token)
    assert real.server_url == url and real.token() == "one-turn-token"


# RSC-06 Nothing is configured without an address, a token or a local address.
@pytest.mark.parametrize(
    "url, token",
    [
        (None, "t"),
        ("http://127.0.0.1:4321/keeplane-server", None),
        ("https://example.test/keeplane-server", "t"),
        ("http://localhost:4321/keeplane-server", "t"),
    ],
)
def test_rsc_06_nothing_without_a_local_address_and_token(monkeypatch, url, token):
    configured = []
    monkeypatch.setattr(result_store, "configure", lambda *a: configured.append(a))
    monkeypatch.delenv("KEEPLANE_RUNTIME_GRANT", raising=False)
    if token:
        monkeypatch.setenv("KEEPLANE_RUNTIME_GRANT", token)
    knowledge_serve.configure_store(url)
    assert configured == []


# ---- The relay route, tried directly ---------------------------------------------------------

SIGN_IN = "kpc_" + "s" * 43
TURN = "one-turn-token"


class Upstream(BaseHTTPRequestHandler):
    """A stand-in server: records every request, answers as `mode` says."""

    protocol_version = "HTTP/1.1"
    seen = None
    mode = "ok"

    def log_message(self, *args):
        pass

    def handle_any(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        type(self).seen.append((self.command, self.path, dict(self.headers)))
        mode = type(self).mode
        if mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "drip":
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            for _ in range(100):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.2)
            return
        body = b'{"answer": 1}'
        status = 200
        if mode == "big":
            body = b"y" * 1000
        if mode == "unauthorized":
            status, body = 401, b'{"error": "no"}'
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if mode == "unauthorized":
            self.send_header("Set-Cookie", "session=abc")
            self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("X-Other", "1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = handle_any


@pytest.fixture
def relay():
    Upstream.seen, Upstream.mode = [], "ok"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = "http://127.0.0.1:%d" % server.server_port
    with usage_relay.Relay(
        "http://127.0.0.1:1/v1", 10, grant=SIGN_IN, token=TURN, server=address
    ) as running:
        running.where = running.server.server_address[1]
        yield running
    server.shutdown()
    server.server_close()


def call(relay, path, *, method="GET", token=TURN, headers=None, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", relay.where, timeout=15)
    send = {"Authorization": "Bearer " + token} if token else {}
    send.update(headers or {})
    connection.request(method, path, body=body, headers=send)
    answer = connection.getresponse()
    data = answer.read()
    result = (answer.status, dict((k.lower(), v) for k, v in answer.getheaders()), data)
    connection.close()
    return result


def raw(relay, text):
    with socket.create_connection(("127.0.0.1", relay.where), timeout=10) as sock:
        sock.sendall(text.encode())
        sock.shutdown(socket.SHUT_WR)
        data = b""
        while chunk := sock.recv(4096):
            data += chunk
    return int(data.split(b" ", 2)[1]) if data else 0


GOOD = "/keeplane-server/api/ext/demo/ping"


# RSC-07 A path that is not plainly /api/ext/... is refused, and nothing reaches the server.
@pytest.mark.parametrize(
    "path",
    [
        "/keeplane-server//x",
        "/keeplane-server/api/ext//x",
        "/keeplane-server/api/ext/x?a=1",
        "/keeplane-server/api/ext/%2fx",
        "/keeplane-server/api/ext/%2e%2e/x",
        "/keeplane-server/api/ext/../x",
        "/keeplane-server/api/ext/x#f",
        "/keeplane-server/api/ext",
        "/keeplane-server/api/runtime/session",
        "/keeplane-server",
    ],
)
def test_rsc_07_odd_paths_are_refused(relay, path):
    assert call(relay, path)[0] == 404
    assert Upstream.seen == []


def test_rsc_07_control_characters_are_refused(relay):
    status = raw(
        relay,
        "GET /keeplane-server/api/ext/a\x7fb HTTP/1.1\r\nHost: x\r\n"
        "Authorization: Bearer %s\r\n\r\n" % TURN,
    )
    assert status in (400, 404) and Upstream.seen == []


def test_rsc_07_no_server_no_route():
    with usage_relay.Relay("http://127.0.0.1:1/v1", 10, grant=SIGN_IN, token=TURN) as bare:
        bare.where = bare.server.server_address[1]
        assert call(bare, GOOD)[0] == 404


def test_rsc_07_absolute_form_and_host_override(relay):
    status = raw(
        relay,
        "GET http://evil.test/keeplane-server/api/ext/x HTTP/1.1\r\n"
        "Host: evil.test\r\nAuthorization: Bearer %s\r\n\r\n" % TURN,
    )
    assert status == 404 and Upstream.seen == []
    # A Host header of the caller's choosing is not passed on: the server's own is used.
    assert call(relay, GOOD, headers={"Host": "evil.test"})[0] == 200
    assert Upstream.seen[0][2]["Host"].startswith("127.0.0.1:")
    assert Upstream.seen[0][2]["Authorization"] == "Bearer " + SIGN_IN


# RSC-08 What comes back: no redirect, no oversized answer, only Content-Type and the body.
def test_rsc_08_redirect_is_a_bad_gateway(relay):
    Upstream.mode = "redirect"
    assert call(relay, GOOD)[0] == 502
    assert len(Upstream.seen) == 1  # not followed


def test_rsc_08_oversized_answer_is_a_bad_gateway(relay, monkeypatch):
    monkeypatch.setattr(usage_relay, "MAX_SERVER_ANSWER", 100)
    Upstream.mode = "big"
    assert call(relay, GOOD)[0] == 502


def test_rsc_08_only_content_type_and_body_come_back(relay):
    Upstream.mode = "unauthorized"
    status, headers, body = call(relay, GOOD)
    assert status == 401 and body == b'{"error": "no"}'
    assert headers["content-type"] == "application/json"
    assert not {"set-cookie", "www-authenticate", "x-other", "location"} & set(headers)


# RSC-09 Only the turn's token: the sign-in token, another token or none is refused.
@pytest.mark.parametrize("token", [SIGN_IN, "another-token", None])
def test_rsc_09_only_the_turns_token(relay, token):
    assert call(relay, GOOD, token=token)[0] == 403
    assert Upstream.seen == []


# RSC-10 The token cannot do what an admin change needs: GET and POST only, and never with the
# header admin changes carry.
@pytest.mark.parametrize("method", ["PUT", "DELETE", "PATCH"])
def test_rsc_10_only_get_and_post(relay, method):
    assert call(relay, GOOD, method=method, body=b"{}")[0] == 405
    assert Upstream.seen == []


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("name", ["X-Keeplane-Action", "x-keeplane-action"])
def test_rsc_10_the_admin_header_is_refused(relay, method, name):
    assert call(relay, GOOD, method=method, headers={name: "1"}, body=b"{}")[0] == 403
    assert Upstream.seen == []


def test_rsc_10_get_and_post_go_through(relay):
    assert call(relay, GOOD)[0] == 200
    assert call(relay, GOOD, method="POST", body=b"{}",
                headers={"Content-Type": "application/json"})[0] == 200
    assert [row[0] for row in Upstream.seen] == ["GET", "POST"]


# RSC-11 One short deadline for the whole call: a server that drips its answer is cut off.
def test_rsc_11_a_dripping_answer_is_cut_off(relay, monkeypatch):
    monkeypatch.setattr(usage_relay, "SERVER_DEADLINE", 0.6)
    Upstream.mode = "drip"
    started = time.monotonic()
    assert call(relay, GOOD)[0] == 502
    assert time.monotonic() - started < 4
    assert usage_relay.SERVER_DEADLINE == 0.6


# RSC-11b A connect that runs past the deadline sends nothing: the call is answered 502 and the
# server never sees the request (or the sign-in).
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_rsc_11_nothing_is_sent_after_a_slow_connect(relay, monkeypatch, method):
    monkeypatch.setattr(usage_relay, "SERVER_DEADLINE", 0.3)
    real = socket.create_connection
    port = relay.server_url.port

    def slow(address, *args, **kwargs):
        if address[1] == port:
            time.sleep(0.8)
        return real(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", slow)
    assert call(relay, GOOD, method=method, body=b"{}" if method == "POST" else None)[0] == 502
    time.sleep(0.3)
    assert Upstream.seen == []


def test_rsc_11_the_deadline_is_short():
    assert usage_relay.SERVER_DEADLINE <= 5.0


# RSC-12 The runtime settings accept the relay's own address and nothing else.
def settings_with(tmp_path, store_url, tools=True):
    repo, results = tmp_path / "repo", tmp_path / "results"
    repo.mkdir(exist_ok=True)
    results.mkdir(exist_ok=True)
    config = runtime_settings("http://127.0.0.1:41234/v1")
    folders = {"repo": str(repo), "results": str(results)}
    if tools:
        entry = knowledge_access.server_entry(
            None, None, store_url=store_url or "http://127.0.0.1:41234/keeplane-server",
            **folders)
        config["mcp"] = {"servers": {knowledge_access.SERVER: entry}}
    return config, folders


def check(tmp_path, store_url, tools=True, entry_url=None):
    config, folders = settings_with(tmp_path, entry_url or store_url, tools)
    opencode_adapter.check_settings(
        config, "http://127.0.0.1:41234/v1",
        **({"tools": folders} if tools else {}), store_url=store_url)


def test_rsc_12_the_relays_own_address_is_accepted(tmp_path):
    check(tmp_path, "http://127.0.0.1:41234/keeplane-server")


@pytest.mark.parametrize(
    "store_url",
    [
        "http://127.0.0.1:41235/keeplane-server",  # another port
        "http://127.0.0.1:41234/other",  # another path
        "http://127.0.0.1:41234/keeplane-server/x",
        "http://localhost:41234/keeplane-server",
        "https://127.0.0.1:41234/keeplane-server",
    ],
)
def test_rsc_12_another_address_is_refused(tmp_path, store_url):
    with pytest.raises(ValueError):
        check(tmp_path, store_url)


def test_rsc_12_no_tool_server_is_refused(tmp_path):
    with pytest.raises(ValueError):
        check(tmp_path, "http://127.0.0.1:41234/keeplane-server", tools=False)


def test_rsc_12_an_entry_that_differs_from_the_address_is_refused(tmp_path):
    with pytest.raises(ValueError):
        check(
            tmp_path, "http://127.0.0.1:41234/keeplane-server",
            entry_url="http://127.0.0.1:41234/keeplane-server --extra")


# RSC-13 The profile in use, not the default one: with a default profile that names another
# server, the call reaches only the server of the profile given with --profile, with its token.
def test_rsc_13_the_profile_given_is_the_one_used(
    connected, runtime, monkeypatch, tmp_path  # noqa: F811
):
    other_calls = []

    class Other(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            other_calls.append((self.path, dict(self.headers)))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_POST = do_GET

    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    default_token = "kpc_" + "d" * 43
    default_path().parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with opened(default_path(), create=True) as profile:
        profile.save(Credential(
            "http://127.0.0.1:%d" % other.server_port, str(uuid.uuid4()), default_token, "r" * 32))
    monkeypatch.setattr(coding, "store_installed", lambda: True)

    def turn(command, **options):
        url, _ = store_url_of((command, options))
        with ask(url, options["env"]["KEEPLANE_RUNTIME_GRANT"]):
            pass
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    try:
        assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0
    finally:
        other.shutdown()
        other.server_close()
    assert other_calls == []
    reached = [c for c in connected.calls if c[1] == "/api/ext/demo/ping"]
    assert len(reached) == 1 and reached[0][2]["Authorization"] == "Bearer " + connected.access
    assert default_token not in json.dumps(connected.calls)
