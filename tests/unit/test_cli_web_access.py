"""Approved web access in `keeplane code`: the relay route, the two tools and the settings.

Cases WA-40 to WA-59 in tests/unit/web-access-cases.md (ADR 036, task 018-01). The server
is a local fake that records what it was sent; the tool server talks to a real relay.
"""

import io
import json
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from components.cli import (
    coding,
    knowledge_access,
    knowledge_serve,
    opencode_adapter,
    result_store,
    server_connection,
    usage_relay,
    web_tools,
)
from tests.unit.test_cli_project_profile import code, connected, runtime  # noqa: F401
from tests.unit.test_knowledge_serve import settings as runtime_settings

TURN = "ab" * 16
GRANT = "kpc_" + "g" * 43
TOKEN = "one-turn-token"
PAGE = "----- fixed header -----\nA page.\n----- end -----"


@pytest.fixture(autouse=True)
def fresh():
    result_store.reset()
    yield
    result_store.reset()


@pytest.fixture
def server():
    """A fake Keeplane server: records each call, answers the web routes from ``state``."""
    state = SimpleNamespace(
        calls=[], status={"on": True, "destinations": ["docs.python.org", "*.example.org/3/"]},
        status_code=200, opened={"allowed": True, "reason": "", "status": 200, "text": PAGE},
        open_code=200, big=0)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, code, value):
            raw = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            state.calls.append(SimpleNamespace(
                method="GET", path=self.path, headers=dict(self.headers), body=None))
            if self.path == "/api/runtime/web/status":
                self.respond(state.status_code, state.status)
            else:
                self.respond(404, {"error": "no"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length else b""
            state.calls.append(SimpleNamespace(
                method="POST", path=self.path, headers=dict(self.headers), body=body))
            if self.path == "/api/runtime/web/open":
                if state.big:
                    self.respond(200, b"x" * state.big)
                else:
                    self.respond(state.open_code, state.opened)
            else:
                self.respond(404, {"error": "no"})

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{http.server_port}"
    yield state
    http.shutdown()
    http.server_close()


def relay_for(server, **options):
    options.setdefault("web_turn", TURN)
    return usage_relay.Relay(
        "https://gateway.invalid/v1", grant=GRANT, token=TOKEN, server=server.url, **options)


def call(relay, method, path, body=None, token=TOKEN, headers=None):
    url = relay.url.rsplit("/v1", 1)[0] + path
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    request = urllib.request.Request(
        url, data=data, method=method,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except HTTPError as error:
        return error.code, None


# WA-40 The relay sends a page request on with the sign-in and the turn's ID, and only the
# address; nothing else the tool server or the model said reaches the server.
def test_wa_40_the_relay_adds_the_sign_in_and_the_turn_and_sends_only_the_address(server):
    with relay_for(server) as relay:
        status, answer = call(
            relay, "POST", "/keeplane-server/web/open", {"url": "https://docs.python.org/3/"},
            headers={"Cookie": "s=1", "X-Forwarded-For": "1.1.1.1"})
    assert (status, answer["text"]) == (200, PAGE)
    sent = server.calls[0]
    assert (sent.method, sent.path) == ("POST", "/api/runtime/web/open")
    assert json.loads(sent.body) == {"url": "https://docs.python.org/3/"}
    assert sent.headers["Authorization"] == "Bearer " + GRANT
    assert sent.headers["X-Keeplane-Turn"] == TURN
    assert "Cookie" not in sent.headers and "X-Forwarded-For" not in sent.headers
    assert TOKEN not in json.dumps(sent.headers)


def test_wa_41_the_relay_serves_status_and_nothing_else_on_the_web_route(server):
    with relay_for(server) as relay:
        status, answer = call(relay, "GET", "/keeplane-server/web/status")
        assert status == 200 and answer["on"] is True
        sent = server.calls[0]
        assert (sent.method, sent.path, sent.headers["X-Keeplane-Turn"]) == (
            "GET", "/api/runtime/web/status", TURN)
        before = len(server.calls)
        for method, path, body in (
            ("GET", "/keeplane-server/web/open", None),
            ("POST", "/keeplane-server/web/status", {}),
            ("GET", "/keeplane-server/web/status?project_id=x", None),
            ("GET", "/keeplane-server/web/turn", None),
            ("POST", "/keeplane-server/web/../web/open", {"url": "https://x.example/"}),
            ("POST", "/keeplane-server/web/open/", {"url": "https://x.example/"}),
            ("POST", "/keeplane-server/web/open?x=1", {"url": "https://x.example/"}),
            ("POST", "/keeplane-server/api/runtime/web/open", {"url": "https://x.example/"}),
        ):
            assert call(relay, method, path, body)[0] in (404, 405), path
        assert len(server.calls) == before


@pytest.mark.parametrize(
    "body",
    [
        {}, {"url": ""}, {"url": 5}, {"url": "https://x.example/", "project_id": "p"},
        {"url": "https://x.example/", "turn_id": TURN}, {"urls": "https://x.example/"},
        [], "text", {"url": "https://x.example/" + "a" * 3000}, b"not json", b"",
    ],
)
def test_wa_42_a_body_with_anything_but_the_address_is_refused(server, body):
    with relay_for(server) as relay:
        assert call(relay, "POST", "/keeplane-server/web/open", body)[0] == 400
    assert server.calls == []


def test_wa_43_only_the_turns_runtime_and_only_a_web_turn_reach_the_route(server):
    with relay_for(server) as relay:
        assert call(relay, "POST", "/keeplane-server/web/open", {"url": "https://x.example/"},
                    token="not-the-token")[0] == 403
        assert call(relay, "POST", "/keeplane-server/web/open", {"url": "https://x.example/"},
                    headers={"X-Keeplane-Action": "1"})[0] == 403
    with relay_for(server, web_turn=None) as relay:
        assert call(relay, "GET", "/keeplane-server/web/status")[0] == 404
        assert call(relay, "POST", "/keeplane-server/web/open", {"url": "https://x.example/"})[0] == 404
    with usage_relay.Relay("https://gateway.invalid/v1", grant=GRANT, token=TOKEN,
                           web_turn=TURN) as relay:  # no server address
        assert call(relay, "GET", "/keeplane-server/web/status")[0] == 404
    assert server.calls == []
    for bad in ("short", "A" * 32, 5, ""):
        with pytest.raises(usage_relay.RelayError):
            relay_for(server, web_turn=bad)


def test_wa_44_a_redirect_or_a_slow_or_large_answer_is_not_passed_on(server):
    server.big = usage_relay.MAX_WEB_ANSWER + 1
    with relay_for(server) as relay:
        assert call(relay, "POST", "/keeplane-server/web/open", {"url": "https://x.example/"})[0] == 502
    server.big = 0
    server.open_code = 302
    with relay_for(server) as relay:
        assert call(relay, "POST", "/keeplane-server/web/open", {"url": "https://x.example/"})[0] == 502
    assert usage_relay.WEB_DEADLINE > 12  # longer than the server's 10 second fetch


def test_wa_45_installed_app_routes_stay_off_unless_asked_for(server):
    with relay_for(server, ext_routes=False) as relay:
        assert call(relay, "GET", "/keeplane-server/api/ext/demo/ping")[0] == 404
        assert call(relay, "GET", "/keeplane-server/web/status")[0] == 200
    with relay_for(server) as relay:
        assert call(relay, "GET", "/keeplane-server/api/ext/demo/ping")[0] == 404  # the fake's own
    assert [c.path for c in server.calls] == ["/api/runtime/web/status", "/api/ext/demo/ping"]


def talk(*messages):
    data = b"".join((json.dumps(message) + "\n").encode() for message in messages)
    sink = io.BytesIO()
    assert knowledge_serve.serve(None, None, io.BytesIO(data), sink, web=True) == 0
    return [json.loads(line) for line in sink.getvalue().splitlines()]


def tool_call(name, arguments, ident=2):
    return {"jsonrpc": "2.0", "id": ident, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def listing():
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


def configured(relay):
    result_store.configure_relay(relay.url.rsplit("/v1", 1)[0] + "/keeplane-server", TOKEN)


# WA-46 With web access on, the tool server offers the two tools, with the approved
# destinations in their descriptions; the open tool returns the page, the search tool
# never searches.
def test_wa_46_two_tools_are_offered_when_the_server_says_web_access_is_on(server):
    with relay_for(server) as relay:
        configured(relay)
        replies = talk(
            listing(),
            tool_call("keeplane_web_open", {"url": "https://docs.python.org/3/"}),
            tool_call("keeplane_web_search", {"query": "python dataclasses"}, 3),
        )
    tools = {row["name"]: row for row in replies[0]["result"]["tools"]}
    assert set(tools) == {"keeplane_web_open", "keeplane_web_search"}
    for row in tools.values():
        assert "docs.python.org, *.example.org/3/" in row["description"]
        assert row["inputSchema"]["additionalProperties"] is False
    assert "Web search is not available" in tools["keeplane_web_search"]["description"]
    assert replies[1]["result"] == {"content": [{"type": "text", "text": PAGE}], "isError": False}
    answer = replies[2]["result"]
    assert answer["isError"] is False
    assert answer["content"][0]["text"] == (
        "Web search is not available. You may open pages on: docs.python.org, *.example.org/3/.")
    # Only the open call reached the server; search never leaves the tool server.
    assert [c.path for c in server.calls] == ["/api/runtime/web/status", "/api/runtime/web/open"]


def test_wa_47_with_web_access_off_neither_tool_is_offered_or_callable(server):
    server.status = {"on": False, "destinations": []}
    with relay_for(server) as relay:
        configured(relay)
        replies = talk(listing(), tool_call("keeplane_web_open", {"url": "https://docs.python.org/"}))
    assert replies[0]["result"]["tools"] == []
    assert replies[1]["error"]["code"] == -32602
    for broken in ({"on": True, "destinations": []}, {"on": "yes", "destinations": ["a.example"]},
                   {"on": True, "destinations": ["bad label with spaces"]}, [], "on"):
        server.status = broken
        with relay_for(server) as relay:
            configured(relay)
            assert talk(listing())[0]["result"]["tools"] == []
    server.status, server.status_code = {"on": True, "destinations": ["a.example"]}, 503
    with relay_for(server) as relay:
        configured(relay)
        assert talk(listing())[0]["result"]["tools"] == []
    # Without a relay address (a tool server started by hand) there are no web tools either.
    result_store.reset()
    assert talk(listing())[0]["result"]["tools"] == []


def test_wa_48_a_refusal_is_an_error_answer_the_model_can_read(server):
    server.opened = {"allowed": False, "reason": "not_approved",
                     "text": "The destination is not approved. You may open pages on: a.example."}
    with relay_for(server) as relay:
        configured(relay)
        replies = talk(tool_call("keeplane_web_open", {"url": "https://other.example/"}))
    assert replies[0]["result"]["isError"] is True
    assert replies[0]["result"]["content"][0]["text"].startswith("The destination is not approved.")
    server.open_code = 503
    with relay_for(server) as relay:
        configured(relay)
        replies = talk(tool_call("keeplane_web_open", {"url": "https://docs.python.org/"}))
    assert replies[0]["result"] == {
        "content": [{"type": "text", "text": web_tools.UNAVAILABLE}], "isError": True}


def test_wa_49_arguments_are_checked_and_answers_are_neutralised_with_a_larger_limit(server):
    server.opened = {"allowed": True, "reason": "", "status": 200,
                     "text": "{env:KEY} {file:/x}\n" + "z" * 21000}
    with relay_for(server) as relay:
        configured(relay)
        replies = talk(
            tool_call("keeplane_web_open", {"url": "https://docs.python.org/"}),
            tool_call("keeplane_web_open", {"url": "https://docs.python.org/", "x": "1"}, 3),
            tool_call("keeplane_web_open", {"url": ""}, 4),
            tool_call("keeplane_web_open", {"url": 5}, 5),
            tool_call("keeplane_web_open", {"url": "https://x.example/" + "a" * 2100}, 6),
            tool_call("keeplane_web_search", {"query": "q" * 201}, 7),
        )
    text = replies[0]["result"]["content"][0]["text"]
    assert "{env:" not in text and "{file:" not in text and "{ env:KEY}" in text
    assert len(text) > knowledge_serve.MAX_OUTPUT  # a page is not cut at the question limit
    assert len(text) <= web_tools.MAX_OUTPUT + 80
    assert all(row["result"]["isError"] for row in replies[1:])
    assert len(server.calls) == 2  # status and the one good open


def test_wa_50_the_destinations_in_a_description_are_cut_at_600_characters(server):
    server.status = {"on": True, "destinations": [f"host{n:03d}.example.org" for n in range(100)]}
    with relay_for(server) as relay:
        configured(relay)
        tools = talk(listing())[0]["result"]["tools"]
    for row in tools:
        shown = row["description"].split("destinations: " if "Approved" in row["description"]
                                         else "pages: ", 1)[1]
        assert len(shown) <= web_tools.LISTED + len(".") + 5
        assert shown.endswith(", ....")


def test_wa_51_the_tool_server_starts_with_only_the_web_flag(tmp_path, monkeypatch):
    args = SimpleNamespace(knowledge=None, index=None, repo=None, results=None, web=True,
                           store_url=None, no_tool_cache=False)
    monkeypatch.setattr(knowledge_serve, "main", lambda *a, **k: 0)
    assert knowledge_serve.run(args) == 0
    args.web = False
    assert knowledge_serve.run(args) == 2


def test_wa_52_the_token_is_taken_out_of_the_environment_once(server, monkeypatch):
    monkeypatch.setenv("KEEPLANE_RUNTIME_GRANT", TOKEN)
    with relay_for(server) as relay:
        knowledge_serve.configure_store(relay.url.rsplit("/v1", 1)[0] + "/keeplane-server")
        import os
        assert "KEEPLANE_RUNTIME_GRANT" not in os.environ
        assert talk(listing())[0]["result"]["tools"]


def test_wa_53_the_settings_check_allows_the_one_reviewed_server_with_the_web_flag(tmp_path):
    relay = "http://127.0.0.1:41234/v1"
    store = "http://127.0.0.1:41234/keeplane-server"
    config = runtime_settings(relay)
    entry = knowledge_access.server_entry(None, store_url=store, web=True)
    assert entry["command"][-3:] == ["--store-url", store, "--web"]
    config["mcp"] = {"servers": {knowledge_access.SERVER: entry}}
    opencode_adapter.check_settings(config, relay, store_url=store, web=True)
    # Not without the flag, not with a flag nobody asked for, not without the relay address.
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(config, relay, store_url=store)
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(config, relay, web=True)
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(config, relay, store_url="http://127.0.0.1:41234/other", web=True)
    plain = runtime_settings(relay)
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(plain, relay, store_url=store, web=True)
    bad = json.loads(json.dumps(config))
    bad["mcp"]["servers"][knowledge_access.SERVER]["command"].append("--other")
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(bad, relay, store_url=store, web=True)
    # The runtime's own web tools stay off whatever else is allowed.
    bad = json.loads(json.dumps(config))
    bad["websearch"] = True
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(bad, relay, store_url=store, web=True)
    bad = json.loads(json.dumps(config))
    bad["plugins"] = [row for row in bad["plugins"] if row != "-opencode.tool.webfetch"]
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(bad, relay, store_url=store, web=True)


def test_wa_54_a_turn_with_a_web_turn_starts_the_tool_server_and_the_relay_route(
        connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: False)
    monkeypatch.setattr(coding, "server_web_turn", lambda *args: TURN)
    seen = []

    def turn(command, **options):
        seen.append(options["env"])
        config = json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"])
        argv = config["mcp"]["servers"][knowledge_access.SERVER]["command"]
        store = argv[argv.index("--store-url") + 1]
        token = options["env"]["KEEPLANE_RUNTIME_GRANT"]
        request = urllib.request.Request(
            store + "/web/status", headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(request, timeout=5) as done:
            seen.append(done.status)
        seen.append(argv)
        with pytest.raises(HTTPError) as closed:
            urllib.request.urlopen(urllib.request.Request(
                store + "/api/ext/x", headers={"Authorization": "Bearer " + token}), timeout=5)
        seen.append(closed.value.code)
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0
    config = json.loads(seen[0]["OPENCODE_CONFIG_CONTENT"])
    argv = seen[2]
    assert argv[-1] == "--web" and argv[-3] == "--store-url"
    assert argv[argv.index("--store-url") + 1].endswith("/keeplane-server")
    assert set(config) >= {"mcp", "websearch"} and config["websearch"] is False
    assert config["plugins"][:3] == ["-opencode.tool.webfetch", "-opencode.tool.websearch",
                                    "-opencode.websearch.*"]
    everything = json.dumps([config, {k: v for k, v in seen[0].items()
                                      if k != "KEEPLANE_RUNTIME_GRANT"}])
    assert connected.access not in everything and TURN not in everything
    # The relay reached the signed-in server's web route with the turn's ID and the sign-in.
    reached = [c for c in connected.calls if c[1] == "/api/runtime/web/status"]
    assert seen[1] == 200 and len(reached) == 1
    # No result store is installed: the routes of installed server apps stay closed.
    assert seen[3] == 404 and not [c for c in connected.calls if "/api/ext/" in c[1]]
    assert reached[0][2]["Authorization"] == "Bearer " + connected.access
    assert reached[0][2]["X-Keeplane-Turn"] == TURN


def test_wa_54_without_a_web_turn_nothing_is_added(connected, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(coding, "store_installed", lambda: False)
    seen = []

    def turn(command, **options):
        seen.append(json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"]))
        return opencode_adapter.subprocess.CompletedProcess(command, 0, "done\n", "")

    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    directory = tmp_path / "repository"
    directory.mkdir()
    assert code(monkeypatch, connected, runtime, str(uuid.uuid4()), directory) == 0
    assert "mcp" not in seen[0] or "--web" not in json.dumps(seen[0]["mcp"])
    with pytest.raises(ValueError):  # web access needs the signed-in server
        opencode_adapter.run(
            "/bin/true", str(directory), "https://gateway.invalid/v1", "coder", "task",
            GRANT, web_turn=TURN)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ({"on": True, "turn_id": TURN, "destinations": ["a.example"]}, TURN),
        ({"on": False, "turn_id": None, "destinations": []}, None),
        ({"on": True, "turn_id": "short", "destinations": []}, None),
        ({"on": True, "turn_id": 5}, None),
        ([], None),
    ],
)
def test_wa_55_the_cli_asks_the_server_for_a_turn_and_treats_anything_else_as_off(
        monkeypatch, answer, expected):
    project = str(uuid.uuid4())
    sent = []

    def request(server, path, credential, **options):
        sent.append((server, path, options))
        return json.dumps(answer).encode()

    monkeypatch.setattr(server_connection, "request", request)
    assert server_connection.web_turn("https://keeplane.invalid", project, GRANT) == expected
    assert sent[0][1:] == ("/api/runtime/web/turn", {"method": "POST", "payload": {"project_id": project}})


def test_wa_56_an_older_or_failing_server_means_web_access_off_but_a_stale_sign_in_stops(monkeypatch):
    project = str(uuid.uuid4())

    def refuses(status):
        def request(*args, **kwargs):
            raise server_connection.ConnectionError("no", status)
        return request

    for status in (404, 403, 400):
        monkeypatch.setattr(server_connection, "request", refuses(status))
        assert server_connection.web_turn("https://keeplane.invalid", project, GRANT) is None

    def unreachable(*args, **kwargs):
        raise server_connection.Unreachable("down")

    monkeypatch.setattr(server_connection, "request", unreachable)
    assert server_connection.web_turn("https://keeplane.invalid", project, GRANT) is None

    def expired(*args, **kwargs):
        raise server_connection.SignInExpired()

    monkeypatch.setattr(server_connection, "request", expired)
    with pytest.raises(server_connection.SignInExpired):
        server_connection.web_turn("https://keeplane.invalid", project, GRANT)
    assert server_connection.web_turn("https://keeplane.invalid", "not-a-uuid", GRANT) is None
    assert hasattr(coding, "server_web_turn")
