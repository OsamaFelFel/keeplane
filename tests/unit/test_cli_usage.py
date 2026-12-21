"""Spec 009 ST31: report each turn's usage and show the developer their own.

The plain-English cases are in cli-usage-cases.md next to this file.
"""

import gzip
import http.client
import io
import json
import socket
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest

from components.cli import keeplane, opencode_adapter, usage, usage_relay
from components.cli.credential_profile import Credential, opened
from components.cli.server_connection import ConnectionError as ServerConnectionError

GRANT = "kpc_" + "g" * 43
NO_COUNTS = {
    "input_tokens": 0,
    "cache_write_tokens": 0,
    "cache_read_tokens": 0,
    "output_tokens": 0,
    "requests": 0,
    "requests_without_usage": 0,
    "requests_without_kinds": 0,
    "requests_cache_unreported": 0,
    "requests_estimated": 0,
}
USAGE = {
    "prompt_tokens": 10,
    "completion_tokens": 5,
    "total_tokens": 15,
    "prompt_tokens_details": {"cached_tokens": 4},
    "completion_tokens_details": {"reasoning_tokens": 2},
}


class Gateway(BaseHTTPRequestHandler):
    """A stand-in gateway; each test sets how it answers."""

    protocol_version = "HTTP/1.1"
    seen: ClassVar[list] = []
    mode = "stream"

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).seen.append(
            {"path": self.path, "headers": dict(self.headers), "body": body}
        )
        mode = type(self).mode
        if mode == "refuse":
            self.answer(401, b'{"error":"no"}', "application/json")
        elif mode == "whole":
            self.answer(
                200,
                json.dumps({"choices": [], "usage": USAGE}).encode(),
                "application/json",
            )
        elif mode == "whole-no-usage":
            self.answer(200, b'{"choices":[]}', "application/json")
        elif mode == "gzip":
            payload = gzip.compress(json.dumps({"usage": USAGE}).encode())
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        else:
            # Streamed in chunks, like an OpenAI-compatible server: the usage
            # chunk comes last, split across two writes.
            events = [b'data: {"choices":[{"delta":{"content":"Hi"}}]}\n\n']
            if mode == "stream":
                final = json.dumps({"choices": [], "usage": USAGE}).encode()
                events += [b"data: " + final[:20], final[20:] + b"\n\n"]
            elif mode == "stream-running":
                for prompt, completion in ((10, 1), (10, 5)):
                    events.append(
                        b"data: "
                        + json.dumps(
                            {
                                "choices": [],
                                "usage": {
                                    "prompt_tokens": prompt,
                                    "completion_tokens": completion,
                                },
                            }
                        ).encode()
                        + b"\n\n"
                    )
            events.append(b"data: [DONE]\n\n")
            if mode == "stall":
                events = events[:1]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for event in events:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(event), event))
                self.wfile.flush()
            if mode == "stall":
                time.sleep(20)  # A model still answering when the turn ends.
            self.wfile.write(b"0\r\n\r\n")

    def answer(self, status, payload, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture
def gateway():
    Gateway.seen, Gateway.mode = [], "stream"
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(
        url=f"http://127.0.0.1:{server.server_port}/v1", port=server.server_port
    )
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def call(
    relay_url,
    model="coder",
    *,
    path="/chat/completions",
    headers=None,
    body=None,
    grant=GRANT,
):
    """What the runtime does: one model request to its provider address."""
    url = urlsplit(relay_url)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    payload = (
        body
        if body is not None
        else json.dumps(
            {
                "model": model,
                "stream": True,
                "messages": [{"role": "user", "content": "x"}],
            }
        ).encode()
    )
    connection.request(
        "POST",
        url.path + path,
        payload,
        {
            "Authorization": "Bearer " + grant,
            "Content-Type": "application/json",
            "X-Keeplane-Project-ID": "project",
            **(headers or {}),
        },
    )
    answer = connection.getresponse()
    data = answer.read()
    connection.close()
    return answer.status, data


# USE-01 The relay passes every request and answer through unchanged and
# counts the usage in each answer, per model, streamed or not.
@pytest.mark.parametrize(
    "mode,expected",
    [
        ("stream", {"input_tokens": 10, "cache_read_tokens": 4, "output_tokens": 5}),
        ("whole", {"input_tokens": 10, "cache_read_tokens": 4, "output_tokens": 5}),
        # ADR 034: usage with no cache field is counted as not reported.
        (
            "stream-running",
            {"input_tokens": 10, "output_tokens": 5, "requests_cache_unreported": 1},
        ),
    ],
)
def test_use_01_relay_counts_each_answer(gateway, mode, expected):
    Gateway.mode = mode
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        assert opencode_adapter.relay_address(relay.url)
        assert relay.url.endswith("/v1")
        status, data = call(relay.url)
        assert status == 200
        if mode.startswith("stream"):
            assert data.endswith(b"data: [DONE]\n\n")
        status, _ = call(relay.url, "large")
        relay.close()
        counts = relay.usage()
    one = {**NO_COUNTS, **expected, "requests": 1}
    assert counts == {"coder": one, "large": one}
    # The request reached the gateway as it was sent, with the runtime's own
    # grant and headers, and no other credential.
    row = Gateway.seen[0]
    assert row["path"] == "/v1/chat/completions"
    assert json.loads(row["body"])["model"] == "coder"
    assert row["headers"]["Authorization"] == "Bearer " + GRANT
    assert row["headers"]["X-Keeplane-Project-ID"] == "project"
    assert row["headers"]["Host"] == f"127.0.0.1:{gateway.port}"
    assert row["headers"]["Accept-Encoding"] == "identity"
    assert relay.upstreams == [("127.0.0.1", gateway.port)] * 2


# USE-02 An answer without usage, or one the relay can't read, counts as a
# request without tokens; a refused request isn't counted; an unreachable
# gateway gives the runtime an error.
def test_use_02_requests_without_usage_and_refusals(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        for mode in ("stream-none", "whole-no-usage", "gzip"):
            Gateway.mode = mode
            assert call(relay.url)[0] == 200
        Gateway.mode = "refuse"
        assert call(relay.url)[0] == 401
        # No JSON model name: passed through, not counted.
        Gateway.mode = "whole"
        assert call(relay.url, body=b"not json")[0] == 200
        relay.close()
        assert relay.usage() == {
            "coder": {**NO_COUNTS, "requests": 3, "requests_without_usage": 3}
        }
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        closed = spare.getsockname()[1]
    with usage_relay.Relay(f"http://127.0.0.1:{closed}/v1", grant=GRANT) as relay:
        status, data = call(relay.url)
        assert status == 502 and b"could not reach the gateway" in data
        relay.close()
        assert relay.usage() == {}


# USE-02 A turn that ends while an answer is still streaming doesn't hold the
# CLI up: the relay stops within its bound and counts that call without tokens.
def test_use_02_a_stalled_answer_does_not_hold_the_turn(gateway):
    Gateway.mode = "stall"
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        url = urlsplit(relay.url)
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
        connection.request(
            "POST",
            url.path + "/chat/completions",
            json.dumps({"model": "coder", "stream": True}).encode(),
            {"Authorization": "Bearer " + GRANT},
        )
        answer = connection.getresponse()
        assert answer.read1(1024).startswith(b"data: ")
        connection.close()  # The runtime has gone.
        started = time.monotonic()
        relay.close(wait=0.2)
        assert time.monotonic() - started < 3
        assert relay.usage() == {
            "coder": {**NO_COUNTS, "requests": 1, "requests_without_usage": 1}
        }


# USE-03 The relay only takes the gateway's own paths and only listens on
# 127.0.0.1; it refuses a gateway address with credentials.
def test_use_03_relay_scope(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(relay.url).port)
        connection.request(
            "POST",
            "/other/chat/completions",
            b"{}",
            {"Content-Length": "2", "Authorization": "Bearer " + GRANT},
        )
        assert connection.getresponse().status == 404
        connection.close()
        assert relay.server.server_address[0] == "127.0.0.1"
    assert all(row["path"].startswith("/v1/") for row in Gateway.seen)
    with pytest.raises(usage_relay.RelayError):
        usage_relay.Relay("https://user:secret@gateway.test/v1", grant=GRANT)


# USE-04 The settings check takes only a loopback relay address.
@pytest.mark.parametrize(
    "address,valid",
    [
        ("http://127.0.0.1:41234/v1", True),
        ("http://127.0.0.1:41234", True),
        ("https://127.0.0.1:41234/v1", False),
        ("http://localhost:41234/v1", False),
        ("http://127.0.0.2:41234/v1", False),
        ("http://[::1]:41234/v1", False),
        ("http://127.0.0.1/v1", False),
        ("http://127.0.0.1:41234/v1/", False),
        ("http://127.0.0.1:41234/v1?x=1", False),
        ("http://user@127.0.0.1:41234/v1", False),
        ("https://gateway.test/v1", False),
        (None, False),
    ],
)
def test_use_04_only_a_loopback_relay(address, valid):
    assert opencode_adapter.relay_address(address) is valid


# USE-05 A turn's settings point the runtime at its relay, and the turn's
# counts come back with the result.
def test_use_05_turn_goes_through_the_relay(gateway, tmp_path, monkeypatch):
    seen = {}

    def version(command, **options):
        return subprocess.CompletedProcess(command, 0, "opencode v2.0.27\n", "")

    def turn(command, **options):
        config = json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"])
        seen["base"] = config["providers"]["keeplane"]["settings"]["baseURL"]
        for _ in range(3):
            call(seen["base"], grant=options["env"]["KEEPLANE_RUNTIME_GRANT"])
        return subprocess.CompletedProcess(command, 0, "", "")

    binary = tmp_path / "runtime"
    binary.touch()
    monkeypatch.setattr(opencode_adapter.subprocess, "run", version)
    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    result = opencode_adapter.run(
        str(binary), str(tmp_path), gateway.url, "coder", "Fix it.", GRANT
    )
    assert opencode_adapter.relay_address(seen["base"])
    assert result.usage == {
        "coder": {
            **NO_COUNTS,
            "input_tokens": 30,
            "cache_read_tokens": 12,
            "output_tokens": 15,
            "requests": 3,
        }
    }
    # The relay is gone once the turn ends.
    with pytest.raises(OSError):
        call(seen["base"])


class Server(BaseHTTPRequestHandler):
    """A stand-in Keeplane server for the usage routes."""

    state = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        state = type(self).state
        state.calls.append(("GET", self.path, None))
        state.headers.append(self.headers.get("Keeplane-Usage-Kinds"))
        url = urlsplit(self.path)
        if url.path == "/api/runtime/session":
            self.respond(
                state.status,
                {"id": state.actor, "username": "developer", "role": "developer"},
            )
            return
        if url.path.endswith("/caching-settings"):
            self.respond(404, {"error": "Not found"})  # an older server
            return
        zone = parse_qs(url.query).get("tz", [None])[0]
        if state.status != 200:
            self.respond(state.status, {"error": "x"})
        elif zone is not None and zone in state.unknown_zones:
            self.respond(400, {"error": "Unknown time zone"})
        else:
            self.respond(200, state.answer)

    def do_POST(self):
        state = type(self).state
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state.calls.append(("POST", self.path, body))
        if self.path == "/api/runtime/usage":
            self.respond(state.report_status, b"")
            return
        self.respond(200, {"project_id": body["project_id"], "name": "Server original"})

    def respond(self, status, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def period(
    input_tokens=0,
    output_tokens=0,
    requests=0,
    without=0,
    cost=None,
    partial=False,
    write=0,
    read=0,
):
    return {
        "input_tokens": input_tokens,
        "cache_write_tokens": write,
        "cache_read_tokens": read,
        "output_tokens": output_tokens,
        "requests": requests,
        "requests_without_usage": without,
        "requests_without_kinds": 0,
        "estimated_cost": cost,
        "cost_partial": partial,
    }


ANSWER = {
    "time_zone": "Europe/Berlin",
    "today": "2026-11-09",
    "month": "2026-11",
    "price_list": {"date": "2026-11-03", "currency": "USD"},
    "models": [
        {
            "model": "cloud",
            "cost_status": "estimate",
            "today": period(2000, 500, 7, 1, "0.003500", write=300, read=1200),
            "this_month": period(
                1_250_000, 210_000, 31, 3, "4.567890", write=50_000, read=900_000
            ),
        },
        {
            "model": "local",
            "cost_status": "local",
            "today": period(1200, 300, 2),
            "this_month": period(1200, 300, 2),
        },
        {
            "model": "unpriced",
            "cost_status": "no_list_price",
            "today": period(),
            "this_month": period(40, 10, 1, 1),
        },
    ],
}


@pytest.fixture
def server(tmp_path):
    state = SimpleNamespace(
        actor=str(uuid.uuid4()),
        calls=[],
        headers=[],
        status=200,
        report_status=204,
        answer=json.loads(json.dumps(ANSWER)),
        unknown_zones=set(),
        access="kpc_" + "a" * 43,
        refresh="r" * 32,
    )
    Server.state = state
    http_server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    thread.start()
    state.issuer = f"http://127.0.0.1:{http_server.server_port}"
    state.path = tmp_path / "profile"
    state.path.mkdir(mode=0o700)
    with opened(state.path) as profile:
        profile.save(Credential(state.issuer, state.actor, state.access, state.refresh))
    yield state
    http_server.shutdown()
    http_server.server_close()
    thread.join(timeout=5)


def keeplane_usage(monkeypatch, server, *extra):
    monkeypatch.setattr(
        "sys.argv", ["keeplane", "usage", "--profile", str(server.path), *extra]
    )
    return keeplane.main()


TABLE = """\
Your usage for today, 9 November 2026, and this month, November 2026.

Model     Period      Input tokens  Output tokens  New input  Cache write  Cache read  Estimated cost
cloud     Today              2,000            500        500          300       1,200  $0.0035
          This month     1,250,000        210,000    300,000       50,000     900,000  $4.57
local     Today              1,200            300      1,200            0           0  —
          This month         1,200            300      1,200            0           0  —
unpriced  Today                  0              0          0            0           0  no list price
          This month            40             10         40            0           0  no list price

Costs are estimates from each provider's list price (price list of 3 November 2026), in US dollars.
cloud: 3 requests didn't report tokens, so its totals may be low.
unpriced: 1 request didn't report tokens, so its totals may be low.
"""


def before_record(text, data):
    """The table without the cost of record lines added after every other line."""
    block = "\n\n" + "\n".join(usage.record_lines(data)) + "\n"
    assert text.endswith(block)
    return text[: -len(block)] + "\n"


# USE-06 `keeplane usage` shows each model's tokens and cost for today and
# this month: an estimate in dollars with the label and the list's date, "—"
# for a local model and "no list price" for a cloud model with no price.
def test_use_06_usage_table(server, monkeypatch, capsys):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server) == 0
    assert before_record(capsys.readouterr().out, ANSWER) == TABLE
    assert server.calls == [("GET", "/api/runtime/usage?tz=Europe%2FBerlin", None)]


# USE-07 The time zone: the machine's, or UTC with "(UTC)" when it can't be
# read or the server doesn't know it.
def test_use_07_time_zone_fallback(server, monkeypatch, capsys):
    monkeypatch.setattr(usage, "machine_time_zone", lambda: None)
    assert keeplane_usage(monkeypatch, server) == 0
    out = capsys.readouterr().out
    assert out.startswith(
        "Your usage for today, 9 November 2026, and this month, November 2026 (UTC).\n"
    )
    assert server.calls == [("GET", "/api/runtime/usage", None)]
    server.calls.clear()
    server.unknown_zones = {"Mars/Base"}
    monkeypatch.setattr(usage, "machine_time_zone", lambda: "Mars/Base")
    assert keeplane_usage(monkeypatch, server) == 0
    assert "November 2026 (UTC).\n" in capsys.readouterr().out
    assert [row[1] for row in server.calls] == [
        "/api/runtime/usage?tz=Mars%2FBase",
        "/api/runtime/usage",
    ]


@pytest.mark.parametrize(
    "environ,link,named,expected",
    [
        ({"TZ": "America/New_York"}, None, None, "America/New_York"),
        ({"TZ": ":Asia/Kolkata"}, None, None, "Asia/Kolkata"),
        ({"TZ": "/usr/share/zoneinfo/Asia/Kathmandu"}, None, None, "Asia/Kathmandu"),
        ({}, "/usr/share/zoneinfo/Europe/Berlin", None, "Europe/Berlin"),
        ({}, "/var/db/timezone/zoneinfo/America/St_Johns", None, "America/St_Johns"),
        (
            {},
            "/usr/share/zoneinfo/posix/Australia/Adelaide",
            None,
            "Australia/Adelaide",
        ),
        ({}, None, "Europe/Lisbon\n", "Europe/Lisbon"),
        ({"TZ": "EST5EDT,M3.2.0,M11.1.0"}, None, None, None),
        ({}, None, None, None),
    ],
)
def test_use_07_machine_time_zone(tmp_path, environ, link, named, expected):
    localtime = tmp_path / "localtime"
    if link:
        target = tmp_path / link.lstrip("/")
        target.parent.mkdir(parents=True)
        target.touch()
        localtime.symlink_to(target)
    timezone_file = tmp_path / "timezone"
    if named:
        timezone_file.write_text(named)
    assert usage.machine_time_zone(environ, localtime, timezone_file) == expected


# USE-08 Notes below the table: a cost that leaves some tokens out, nothing
# used yet, and no label when nothing has a cost.
def test_use_08_notes_and_empty_state():
    partial = json.loads(json.dumps(ANSWER))
    partial["models"] = partial["models"][:1]
    partial["models"][0]["today"]["cost_partial"] = True
    text = usage.table(partial)
    block = "\n\n" + "\n".join(usage.record_lines(partial))
    assert text.endswith(block)
    assert text[: -len(block)].endswith(
        "cloud: some of its tokens couldn't be priced, so its cost may be low."
    )
    local_only = json.loads(json.dumps(ANSWER))
    local_only["models"] = local_only["models"][1:2]
    assert "Costs are estimates" not in usage.table(local_only)
    empty = {**ANSWER, "models": []}
    assert usage.table(empty, utc=True) == (
        "Your usage for today, 9 November 2026, and this month, November 2026 (UTC)."
        "\n\nYou haven't used any models this month."
    )
    assert [
        usage.dollars(value)
        for value in (
            "0.000000",
            "0.000012",
            "0.010000",
            "0.999999",
            "1.005000",
            "1234.5",
        )
    ] == ["$0.00", "$0.000012", "$0.01", "$0.999999", "$1.01", "$1,234.50"]


# USE-08 Nothing used this month, through the command: the heading and the
# empty-state line only, with no table and no estimate label, and exit 0.
@pytest.mark.parametrize("zone,utc", [("Europe/Berlin", ""), (None, " (UTC)")])
def test_use_08_nothing_used_shows_no_table(server, monkeypatch, capsys, zone, utc):
    monkeypatch.setattr(usage, "machine_time_zone", lambda: zone)
    server.answer = {**ANSWER, "models": []}
    assert keeplane_usage(monkeypatch, server) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "Your usage for today, 9 November 2026, and this month, November 2026"
        + utc
        + ".\n\nYou haven't used any models this month.\n"
    )
    assert "Model" not in captured.out and "Costs are estimates" not in captured.out
    assert captured.err == ""


# USE-09 Only my own usage: the command has no option for another developer,
# and the request names nobody.
def test_use_09_only_my_own_usage(server, monkeypatch, capsys):
    for option in ("--account", "--user", "--developer", "--all"):
        with pytest.raises(SystemExit):
            keeplane_usage(monkeypatch, server, option, "someone")
    capsys.readouterr()
    monkeypatch.setattr(usage, "machine_time_zone", lambda: "UTC")
    assert keeplane_usage(monkeypatch, server) == 0
    assert [row[1] for row in server.calls] == ["/api/runtime/usage?tz=UTC"]


# USE-10 Signed out, an expired sign-in, an older server and a bad answer.
def test_use_10_sign_in_and_server_problems(server, monkeypatch, capsys):
    monkeypatch.setattr(usage, "machine_time_zone", lambda: None)
    server.status = 401
    assert keeplane_usage(monkeypatch, server) == 1
    assert capsys.readouterr().err == (
        "Your Keeplane sign-in has expired. Run `keeplane login` to sign in again.\n"
    )
    server.status = 404
    assert keeplane_usage(monkeypatch, server) == 1
    assert capsys.readouterr().err == (
        "This Keeplane server doesn't show usage yet. Ask your admin to update it.\n"
    )
    server.status = 200
    for broken in (
        {"models": []},
        {**ANSWER, "models": [{**ANSWER["models"][1], "cost_status": "estimate"}]},
        {**ANSWER, "models": [{**ANSWER["models"][0], "account": "x"}]},
        {**ANSWER, "price_list": {"date": "2026-11-03", "currency": "EUR"}},
    ):
        server.answer = broken
        assert keeplane_usage(monkeypatch, server) == 1
        assert capsys.readouterr().err == "The server returned invalid usage.\n"
    (server.path / "credential.json").unlink()
    server.calls.clear()
    assert keeplane_usage(monkeypatch, server) == 1
    assert capsys.readouterr().err == (
        "You're signed out of Keeplane, so nothing was sent. "
        "Run `keeplane login` to sign in.\n"
    )
    assert server.calls == []


# USE-11 After a turn, one report per model it used; a failed report warns
# and never fails the turn.
def test_use_11_report_after_a_turn(server):
    project = str(uuid.uuid4())
    counts = {
        "coder": {
            "input_tokens": 30,
            "cache_write_tokens": 5,
            "cache_read_tokens": 12,
            "output_tokens": 15,
            "requests": 3,
            "requests_without_usage": 1,
            "requests_without_kinds": 2,
            "requests_cache_unreported": 0,
        },
        "large": dict(NO_COUNTS),
    }
    assert usage.report_turn(server.issuer, project, server.access, counts) == ""
    assert server.calls == [
        (
            "POST",
            "/api/runtime/usage",
            {
                "project_id": project,
                "model": "coder",
                "input_tokens": 30,
                "cache_write_tokens": 5,
                "cache_read_tokens": 12,
                "output_tokens": 15,
                "requests": 3,
                "requests_without_usage": 1,
                "requests_without_kinds": 2,
                "requests_cache_unreported": 0,
            },
        )
    ]
    # The mode trimming ran in is sent when the row has it, and left out otherwise.
    for mode, sent in (("cache", "cache"), ("trim", "trim"), ("mystery", None), (None, None)):
        server.calls.clear()
        row = dict(counts["coder"], **({} if mode is None else {"trim_mode": mode}))
        assert usage.report_turn(server.issuer, project, server.access, {"coder": row}) == ""
        assert server.calls[0][2].get("trim_mode") == sent
    assert usage.report_turn(server.issuer, project, server.access, {}) == ""
    for status in (401, 403, 503):
        server.report_status = status
        assert usage.report_turn(server.issuer, project, server.access, counts) == (
            "Keeplane couldn't record this task's usage of coder, so "
            "`keeplane usage` may show less than you used.\n"
        )
    # Several failed models are listed as "A and B", "A, B and C".
    row = counts["coder"]
    assert usage.report_turn(
        server.issuer, project, server.access, {"large": row, "coder": row}
    ) == (
        "Keeplane couldn't record this task's usage of coder and large, so "
        "`keeplane usage` may show less than you used.\n"
    )
    assert usage.report_turn(
        server.issuer, project, server.access, {"c": row, "a": row, "b": row}
    ) == (
        "Keeplane couldn't record this task's usage of a, b and c, so "
        "`keeplane usage` may show less than you used.\n"
    )


@pytest.fixture
def coding(server, gateway, tmp_path, monkeypatch):
    """`keeplane code` with a stand-in runtime that calls its relay twice.

    The test sets ``ending`` to how the runtime's turn ends after those calls.
    """
    project = str(uuid.uuid4())
    server.answer = {"project_id": project, "models": [{"id": "coder"}]}
    state = SimpleNamespace(project=project, calls=0, ending=None)

    def version(command, **options):
        return subprocess.CompletedProcess(command, 0, "opencode v2.0.27\n", "")

    def turn(command, **options):
        config = json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"])
        base = config["providers"]["keeplane"]["settings"]["baseURL"]
        grant = options["env"]["KEEPLANE_RUNTIME_GRANT"]
        for _ in range(2):
            assert call(base, grant=grant)[0] == 200
            state.calls += 1
        if state.ending is not None:
            return state.ending(command)
        return subprocess.CompletedProcess(command, 0, "Coding finished.\n", "")

    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir()
    monkeypatch.setattr(opencode_adapter.subprocess, "run", version)
    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    monkeypatch.setattr(
        keeplane.coding,
        "chosen_model",
        lambda issuer, project_id, model, credential, notify: model,
    )

    def code():
        monkeypatch.setattr(
            "sys.argv",
            [
                "keeplane",
                "code",
                "--profile",
                str(server.path),
                "--project",
                project,
                "--name",
                "Repo",
                "--model",
                "coder",
                "--runtime",
                str(binary),
                "--gateway",
                gateway.url,
                "--directory",
                str(directory),
                "Fix it.",
            ],
        )
        return keeplane.main()

    state.code = code
    return state


def reports(server):
    """The reports a turn sent, each without its ``report_id`` (a UUID, checked here)."""
    bodies = [dict(row[2]) for row in server.calls if row[1] == "/api/runtime/usage"]
    for body in bodies:
        assert str(uuid.UUID(body.pop("report_id"))) is not None
    return bodies


def test_use_11_keeplane_code_reports_and_keeps_the_turn(server, coding, capsys):
    assert coding.code() == 0
    assert capsys.readouterr().out == "Coding finished.\n"
    assert reports(server) == [
        {
            "project_id": coding.project,
            "model": "coder",
            "input_tokens": 20,
            "cache_write_tokens": 0,
            "cache_read_tokens": 8,
            "output_tokens": 10,
            "requests": 2,
            "requests_without_usage": 0,
            "requests_without_kinds": 0,
            "requests_cache_unreported": 0,
            "provider_kind": "other",
            "trim_mode": "trim",  # kind other: trim mode
            # Trimming was on and trimmed nothing: recorded zeros, not missing.
            "trimmed_chars": 0,
            "trimmed_results": 0,
            # The turn's tool server ran: its counts are recorded, at zero.
            "recalls": 0,
            "tool_cache_hits": 0,
            "tool_cache_misses": 0,
        }
    ]
    server.report_status = 503
    assert coding.code() == 0
    captured = capsys.readouterr()
    assert captured.out == "Coding finished.\n"
    assert captured.err.endswith(
        "Keeplane couldn't record this task's usage of coder, "
        "so `keeplane usage` may show less than you used.\n"
    )
    assert server.access not in captured.err


def expired(command):
    events = [{"type": "step_start"}, {"type": "error", "error": {"statusCode": 401}}]
    stdout = "".join(json.dumps(event) + "\n" for event in events)
    return subprocess.CompletedProcess(command, 1, stdout, "")


def cancelled(command):
    raise KeyboardInterrupt


def terminated(command):
    raise opencode_adapter.Cancelled


def timed_out(command):
    # What the real runner raises: the partial stream is on the exception.
    raise subprocess.TimeoutExpired(
        command, 300, output='{"type":"step_start"}\n', stderr="log line\n"
    )


# USE-11 A turn that ends in an expired sign-in sends no usage report, even
# though the relay counted calls.
def test_use_11_no_report_after_an_expired_sign_in(server, coding, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    coding.ending = expired
    assert coding.code() == 1
    assert coding.calls == 2
    assert reports(server) == []
    assert "Your Keeplane sign-in has expired, so nothing more was sent." in (
        capsys.readouterr().err
    )


def one_report(coding, **extra):
    return {
        "project_id": coding.project,
        "model": "coder",
        "input_tokens": 20,
        "cache_write_tokens": 0,
        "cache_read_tokens": 8,
        "output_tokens": 10,
        "requests": 2,
        "requests_without_usage": 0,
        "requests_without_kinds": 0,
        "requests_cache_unreported": 0,
        # Task 015-08: an older server names no kind, so the turn's is "other".
        "provider_kind": "other",
        "trim_mode": "trim",
        **extra,
    }


# USE-15 (task 013-22) A turn that times out is reported like a finished one,
# marked as timed out; its exit status and message stay as before and what the
# runtime had written is kept.
def test_use_15_a_timed_out_turn_is_reported_and_marked(server, coding, capsys):
    coding.ending = timed_out
    assert coding.code() == 124
    assert coding.calls == 2
    assert reports(server) == [one_report(coding, timed_out_turns=1)]
    captured = capsys.readouterr()
    assert captured.out == '{"type":"step_start"}\n'
    assert captured.err == "Coding turn timed out; review any edits before retrying.\n"
    assert server.access not in captured.out + captured.err


def test_use_15_a_timed_out_turn_whose_report_fails_still_stops_the_same_way(
    server, coding, capsys
):
    coding.ending = timed_out
    server.report_status = 503
    assert coding.code() == 124
    err = capsys.readouterr().err
    assert "Keeplane couldn't record this task's usage of coder" in err
    assert err.endswith("Coding turn timed out; review any edits before retrying.\n")


def test_use_15_a_timed_out_turn_with_no_model_call_sends_no_report(
    server, coding, monkeypatch, capsys
):
    def hangs(command, **options):
        raise subprocess.TimeoutExpired(command, 300)

    monkeypatch.setattr(opencode_adapter, "coding_turn", hangs)
    assert coding.code() == 124
    assert reports(server) == []
    assert capsys.readouterr().out == ""


# USE-15 A turn the developer cancels (Ctrl-C) or that is terminated is
# reported too, without the timed-out mark.
@pytest.mark.parametrize(
    "ending,status",
    [(cancelled, 130), (terminated, 143)],
    ids=["ctrl-c", "sigterm"],
)
def test_use_15_a_cancelled_turn_is_reported_unmarked(
    server, coding, capsys, ending, status
):
    coding.ending = ending
    assert coding.code() == status
    assert reports(server) == [one_report(coding)]


# USE-15 The real runner: a runtime that answers through its relay and then
# hangs is stopped at the time limit, and the adapter hands its usage and its
# partial output to the caller on the exception.
def test_use_15_the_adapter_keeps_usage_and_output_when_the_runtime_hangs(
    gateway, tmp_path
):
    script = tmp_path / "hang.py"
    script.write_text(
        "import json, os, sys, time, http.client, urllib.parse\n"
        "if sys.argv[1] == '--version':\n"
        "    print('opencode v2.0.27'); raise SystemExit\n"
        "base = json.loads(os.environ['OPENCODE_CONFIG_CONTENT'])"
        "['providers']['keeplane']['settings']['baseURL']\n"
        "u = urllib.parse.urlsplit(base)\n"
        "c = http.client.HTTPConnection(u.hostname, u.port)\n"
        "c.request('POST', u.path + '/chat/completions', body=b'{\"model\":\"coder\"}',"
        " headers={'Authorization': 'Bearer ' + os.environ['KEEPLANE_RUNTIME_GRANT'],"
        " 'Content-Type': 'application/json'})\n"
        "c.getresponse().read()\n"
        "print('partial event', flush=True)\n"
        "time.sleep(60)\n"
    )
    binary = tmp_path / "runtime"
    binary.write_text("#!/bin/sh\nexec python3 " + str(script) + ' "$@"\n')
    binary.chmod(0o755)
    directory = tmp_path / "repository"
    directory.mkdir()
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        opencode_adapter.run(
            str(binary), str(directory), gateway.url, "coder", "Fix it.", GRANT, 3
        )
    assert time.monotonic() - started < 30
    assert stopped.value.usage["coder"]["requests"] == 1
    assert stopped.value.usage["coder"]["input_tokens"] == 10
    assert "partial event" in stopped.value.output
    assert GRANT not in stopped.value.output + stopped.value.stderr


# USE-12 The relay sends on only this turn's requests: one without this turn's
# grant (another local user or program on the port) is refused with 403, not
# sent to the gateway and not counted.
@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer someone-else"},
        {"Authorization": "Bearer " + GRANT + "x"},
        {"Authorization": "Basic " + GRANT},
        {"Authorization": ""},
    ],
    ids=["other-grant", "longer", "other-scheme", "empty"],
)
def test_use_12_only_this_turns_grant(gateway, headers):
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        status, data = call(relay.url, headers=headers)
        assert status == 403 and b"only this Keeplane turn" in data
        # No Authorization header at all.
        url = urlsplit(relay.url)
        connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
        connection.request(
            "POST",
            url.path + "/chat/completions",
            b'{"model":"coder"}',
            {"Content-Type": "application/json"},
        )
        assert connection.getresponse().status == 403
        connection.close()
        # This turn's own request still goes through.
        assert call(relay.url)[0] == 200
        relay.close()
        assert relay.upstreams == [("127.0.0.1", gateway.port)]
        assert relay.usage()["coder"]["requests"] == 1
    assert len(Gateway.seen) == 1
    assert Gateway.seen[0]["headers"]["Authorization"] == "Bearer " + GRANT


def test_use_12_relay_needs_a_grant(gateway):
    for grant in (None, ""):
        with pytest.raises(usage_relay.RelayError):
            usage_relay.Relay(gateway.url, grant=grant)


# TOK-02 With a runtime token, the runtime's request is accepted by it, the
# gateway receives the grant in its place, and the grant itself is not accepted.
def test_tok_02_runtime_token_stands_in_for_the_grant(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT, token="one-turn-token") as relay:
        assert call(relay.url, grant="one-turn-token")[0] == 200
        status, data = call(relay.url, grant=GRANT)
        assert status == 403 and b"only this Keeplane turn" in data
        relay.close()
    assert len(Gateway.seen) == 1
    assert Gateway.seen[0]["headers"]["Authorization"] == "Bearer " + GRANT
    assert "one-turn-token" not in json.dumps(Gateway.seen[0]["headers"])


def test_use_05_cache_reads_and_writes_count_as_input():
    from components.cli import usage_relay

    # OpenAI-shaped: prompt_tokens already includes the cached part.
    assert usage_relay.tokens(
        {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 4},
            "cache_read_input_tokens": 4,
        }
    ) == (10, 5)
    # Anthropic-shaped: input_tokens is the uncached part only.
    assert usage_relay.tokens(
        {
            "input_tokens": 10,
            "output_tokens": 5,
            "cache_read_input_tokens": 100,
            "cache_creation_input_tokens": 20,
        }
    ) == (130, 5)
    assert usage_relay.tokens({"input_tokens": 10, "output_tokens": 5}) == (10, 5)


def kinds(usage):
    return usage_relay.kinds(usage)


# USE-13 The relay splits each answer's input into new, cache write and cache
# read (ADR 031 section 6): the gateway's OpenAI shape, the top-level names
# when the details are missing, the Anthropic shape, and missing fields.
@pytest.mark.parametrize(
    "usage_object,expected",
    [
        # (new, write, read, output, kinds reported)
        (
            {
                "prompt_tokens": 100,
                "completion_tokens": 7,
                "prompt_tokens_details": {
                    "cached_tokens": 30,
                    "cache_write_tokens": 20,
                },
                "cache_read_input_tokens": 30,
                "cache_creation_input_tokens": 20,
            },
            (50, 20, 30, 7, True),
        ),
        (
            {
                "prompt_tokens": 100,
                "completion_tokens": 7,
                "cache_read_input_tokens": 30,
                "cache_creation_input_tokens": 20,
            },
            (50, 20, 30, 7, True),
        ),
        (
            {
                "prompt_tokens": 100,
                "completion_tokens": 7,
                "prompt_tokens_details": {"cached_tokens": 30},
                "cache_creation_input_tokens": 20,
            },
            (50, 20, 30, 7, True),
        ),
        ({"prompt_tokens": 100, "completion_tokens": 7}, (100, 0, 0, 7, True)),
        (
            {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100},
            (10, 0, 100, 5, True),
        ),
        (
            {
                "input_tokens": 10,
                "output_tokens": 5,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 20,
            },
            (10, 20, 100, 5, True),
        ),
        # Parts larger than the whole: the kinds were not reported.
        (
            {
                "prompt_tokens": 50,
                "completion_tokens": 7,
                "prompt_tokens_details": {
                    "cached_tokens": 40,
                    "cache_write_tokens": 20,
                },
            },
            (50, 0, 0, 7, False),
        ),
    ],
)
def test_use_13_input_by_kind(usage_object, expected):
    assert kinds(usage_object) == expected
    assert kinds({"nothing": 1}) is None


def stream_answer(events):
    reader = usage_relay.Reader(True)
    for event in events:
        reader.feed(b"data: " + json.dumps(event).encode() + b"\n\n")
    reader.feed(b"data: [DONE]\n\n")
    return reader.finish()


# USE-13 A streamed answer keeps the last usage; a whole one is read as is; an
# answer whose parts exceed the whole counts as all new and as "without kinds".
def test_use_13_streamed_and_whole_answers_by_kind():
    early = {"usage": {"prompt_tokens": 100, "completion_tokens": 1}}
    last = {
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 9,
            "prompt_tokens_details": {"cached_tokens": 60, "cache_write_tokens": 10},
        }
    }
    assert stream_answer([early, {"choices": []}, last]) == (30, 10, 60, 9, True)
    whole = usage_relay.Reader(False)
    whole.feed(json.dumps(last).encode())
    assert whole.finish() == (30, 10, 60, 9, True)
    # Anthropic-shaped events are read too.
    assert stream_answer(
        [
            {
                "usage": {
                    "input_tokens": 3,
                    "output_tokens": 2,
                    "cache_read_input_tokens": 8,
                }
            }
        ]
    ) == (3, 0, 8, 2, True)


def test_use_13_parts_larger_than_the_whole_are_counted_apart():
    relay = usage_relay.Relay("http://127.0.0.1:9/v1", grant=GRANT)
    try:
        relay.record("coder", (6, 0, 4, 5, True))
        relay.record("coder", (50, 0, 0, 7, False))
        relay.record("coder", None)
    finally:
        relay.close(wait=0)
    # The request with no usage is priced at the dearest request so far (the second,
    # by tokens) and counted as estimated (ADR 035 section 9).
    assert relay.usage() == {
        "coder": {
            "input_tokens": 110,
            "cache_write_tokens": 0,
            "cache_read_tokens": 4,
            "output_tokens": 19,
            "requests": 3,
            "requests_without_usage": 1,
            "requests_without_kinds": 1,
            "requests_cache_unreported": 0,
            "requests_estimated": 1,
        }
    }
    # input_tokens stays the sum of the three kinds.


# USE-13 The turn report carries the two cache counts and the count of
# requests without kinds.
def test_use_13_report_carries_cache_counts(server):
    project = str(uuid.uuid4())
    row = {**NO_COUNTS, "input_tokens": 9, "cache_write_tokens": 2, "requests": 1}
    row["cache_read_tokens"] = 3
    row["requests_without_kinds"] = 1
    assert usage.report_turn(server.issuer, project, server.access, {"m": row}) == ""
    sent = server.calls[-1][2]
    assert sent["cache_write_tokens"] == 2 and sent["cache_read_tokens"] == 3
    assert sent["requests_without_kinds"] == 1


KIND_FIELDS = ("cache_write_tokens", "cache_read_tokens", "requests_without_kinds")


def without_kinds(answer):
    """What a server from before ADR 031 section 6 answers."""
    old = json.loads(json.dumps(answer))
    for row in old["models"]:
        for name in ("today", "this_month"):
            for field in KIND_FIELDS:
                del row[name][field]
    return old


# USE-13 The answer check accepts periods with all three kind fields or none
# (an older server), and refuses some of them, a cache larger than the input or
# more requests without kinds than requests; the table then shows all input as
# new.
def test_use_13_old_and_new_server_answers():
    new = json.dumps(ANSWER)
    assert usage.checked(new)["models"][0]["today"]["cache_read_tokens"] == 1200
    old = without_kinds(ANSWER)
    assert usage.checked(json.dumps(old))
    text = usage.table(old)
    assert "Cache write" in text
    assert (
        "cloud     Today              2,000            500      2,000            0           0"
        in text
    )
    bad = []
    for field in KIND_FIELDS:  # one field missing
        answer = json.loads(new)
        del answer["models"][0]["today"][field]
        bad.append(answer)
    big = json.loads(new)
    big["models"][0]["today"]["cache_read_tokens"] = 5000
    bad.append(big)
    many = json.loads(new)
    many["models"][0]["today"]["requests_without_kinds"] = 99
    bad.append(many)
    for answer in bad:
        with pytest.raises(ServerConnectionError):
            usage.checked(json.dumps(answer))


# USE-14 The CLI always asks for the kinds (the header an older server ignores);
# an older server's answer, without them, shows all input as new.
def test_use_14_new_cli_against_an_old_server(server, monkeypatch, capsys):
    server.answer = without_kinds(ANSWER)
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server) == 0
    out = capsys.readouterr().out
    assert "  2,000            500      2,000            0           0" in out
    assert server.headers == ["1"]
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["kinds_reported"] is False
    assert shown["models"][0]["today"]["cache_read_tokens"] == 0
    assert shown["models"][0]["today"]["requests_without_kinds"] == 0
    assert shown["models"][0]["today"]["input_tokens"] == 2000


# USE-14 `keeplane usage --json` prints the checked answer, with the three
# kinds in every period and nothing but the answer on stdout.
def test_use_14_json_output(server, monkeypatch, capsys):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    out = capsys.readouterr().out
    expected = json.loads(
        json.dumps({**ANSWER, "savings": None, "kinds_reported": True})
    )
    for row in expected["models"]:
        for period in ("today", "this_month"):
            row[period]["timed_out_turns"] = 0  # task 013-22: none from this server
            # ADR 034: an older answer has no count; null is "not recorded".
            row[period]["requests_cache_unreported"] = None
            row[period]["cache_read_not_priced"] = False
            # ADR 035 section 9: an older server has no charge and no estimate.
            row[period].update(
                requests_estimated=0, provider_charge_usd=None,
                provider_charge_requests=None, provider_charge_complete=False)
    # The cost of record is added to each period and over all models, nothing else.
    record = {
        ("cloud", "today"): ("0.003500", "estimated"),
        ("cloud", "this_month"): ("4.567890", "estimated"),
        ("unpriced", "today"): ("0", "estimated"),
    }
    for row in expected["models"]:
        for period in ("today", "this_month"):
            row[period]["cost_of_record_usd"], row[period]["cost_basis"] = record.get(
                (row["model"], period), (None, None))
    expected["totals"] = {
        name: {"cost_of_record_usd": None, "cost_basis": None}
        for name in ("today", "this_month")
    }
    assert json.loads(out) == expected
    assert list(json.loads(out)) == [
        "time_zone",
        "today",
        "month",
        "price_list",
        "models",
        "savings",
        "kinds_reported",
        "totals",
    ]
    assert server.headers == ["1"]
    # A server that doesn't know the zone: UTC, still with the header.
    server.unknown_zones = {"Mars/Base"}
    monkeypatch.setattr(usage, "machine_time_zone", lambda: "Mars/Base")
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    assert json.loads(capsys.readouterr().out)["models"]
    assert server.headers == ["1", "1", "1"]
    # A signed-in token never reaches the output.
    assert server.access not in out


# USE-15 (task 013-22) An answer with the timed-out count shows a line for the
# model, in the table and (as the count) in --json; the count is checked.
def test_use_15_usage_shows_timed_out_turns(server, monkeypatch, capsys):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    for row in server.answer["models"]:
        for name in ("today", "this_month"):
            row[name]["timed_out_turns"] = 0
    server.answer["models"][0]["today"]["timed_out_turns"] = 1
    server.answer["models"][0]["this_month"]["timed_out_turns"] = 2
    assert keeplane_usage(monkeypatch, server) == 0
    out = capsys.readouterr().out
    assert "cloud: 2 turns timed out; the usage they recorded is included." in out
    assert "local: " not in out.split("Costs are estimates")[1]
    server.answer["models"][0]["this_month"]["timed_out_turns"] = 1
    assert keeplane_usage(monkeypatch, server) == 0
    assert "cloud: 1 turn timed out; the usage it recorded is included." in (
        capsys.readouterr().out
    )
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["models"][0]["this_month"]["timed_out_turns"] == 1
    assert shown["models"][1]["this_month"]["timed_out_turns"] == 0


@pytest.mark.parametrize(
    "bad", [-1, "1", True, 99], ids=["negative", "text", "bool", "too-many"]
)
def test_use_15_a_wrong_timed_out_count_is_an_invalid_answer(
    server, monkeypatch, capsys, bad
):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    server.answer["models"][0]["this_month"]["timed_out_turns"] = bad
    assert keeplane_usage(monkeypatch, server) == 1
    assert "The server returned invalid usage." in capsys.readouterr().err


# USE-13 `keeplane usage --json` keeps "input_tokens" (all kinds) and
# "output_tokens" and adds the three kinds: the knowledge backtest reads them
# from that answer (ADR 031 section 6), not from the table.
def test_use_13_table_keeps_the_backtest_columns():
    from components.cli import knowledge_backtest
    from components.cli.knowledge_backtest import Usage

    answer = json.loads(json.dumps({**ANSWER, "kinds_reported": True}))
    for row in answer["models"]:
        for name in ("today", "this_month"):
            row[name]["requests_without_usage"] = 0
    read = knowledge_backtest.parse_usage(json.dumps(answer))
    assert {m: tuple(u[:2]) for m, u in read.items()} == {
        "cloud": (1_250_000, 210_000),
        "local": (1200, 300),
        "unpriced": (40, 10),
    }
    # Input is all kinds; new input is what is left after write and read.
    assert read["cloud"][2:5] == (300_000, 50_000, 900_000)
    assert isinstance(read["cloud"], Usage)


# USE-13 A prompt_tokens that isn't a whole number isn't the OpenAI shape: the
# usage reads as it did before (input_tokens, or nothing).
@pytest.mark.parametrize(
    "usage_object,expected",
    [
        ({"prompt_tokens": None, "completion_tokens": None}, None),
        ({"prompt_tokens": "x"}, None),
        ({"prompt_tokens": -1}, None),
        (
            {"prompt_tokens": None, "input_tokens": 7, "output_tokens": 2},
            (7, 0, 0, 2, True),
        ),
        # The Responses API: input_tokens includes the cached part.
        (
            {
                "input_tokens": 10,
                "output_tokens": 2,
                "input_tokens_details": {"cached_tokens": 4},
            },
            (6, 0, 4, 2, True),
        ),
        (
            {
                "input_tokens": 3,
                "output_tokens": 2,
                "input_tokens_details": {"cached_tokens": 4},
            },
            (3, 0, 0, 2, False),
        ),
    ],
)
def test_use_13_shapes_that_are_not_openai(usage_object, expected):
    assert kinds(usage_object) == expected


# USE-13 An answer whose usage can't be read counts as a request without usage.
def test_use_13_unreadable_prompt_tokens_count_as_without_usage():
    reader = usage_relay.Reader(False)
    reader.feed(json.dumps({"usage": {"prompt_tokens": None}}).encode())
    assert reader.finish() is None
    assert usage_relay.tokens({"prompt_tokens": None, "input_tokens": 7}) == (7, 0)


# USE-14 `--json` against a server without the route and against an invalid
# answer: the message on stderr, exit 1, nothing on stdout.
@pytest.mark.parametrize("status,bad", [(404, False), (200, True)])
def test_use_14_json_failures(server, monkeypatch, capsys, status, bad):
    server.status = status
    if bad:
        server.answer = {"models": "nope"}
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server, "--json") == 1
    out = capsys.readouterr()
    assert out.out == "" and out.err.strip()


# The request helper never lets a caller replace its own headers.
@pytest.mark.parametrize(
    "name", ["Authorization", "accept", "Content-Type", "HOST", "content-length"]
)
def test_use_14_reserved_headers_are_refused(name):
    from components.cli import server_connection

    with pytest.raises(ServerConnectionError):
        server_connection.request(
            "https://keeplane.example",
            "/api/runtime/usage",
            "token",
            headers={name: "x"},
        )


SAVING = {
    "used": None,
    "tokens_saved": None,
    "cost_saved": None,
    "status": "none",
    "cost_partial": False,
}


def layers(**changes):
    return {
        name: {**SAVING, **changes.get(name, {})} for name, _ in usage.SAVINGS_LAYERS
    }


def with_savings(rows):
    return {**json.loads(json.dumps(ANSWER)), "savings": rows}


SAVINGS_ROWS = [
    {
        "provider": "anthropic",
        "model": "cloud",
        "today": layers(),
        "this_month": layers(
            provider_cache={
                "used": 40,
                "tokens_saved": 900000,
                "cost_saved": "0.810000",
                "status": "priced",
            },
            trimming={
                "used": 12,
                "tokens_saved": 25000,
                "cost_saved": "0.025000",
                "status": "estimate",
            },
            recall={"used": 3, "status": "not_measured"},
            tool_result_cache={"used": 7, "misses": 2, "status": "not_measured"},
            stored_answers={"status": "not_recorded"},
            knowledge_layers={"status": "not_reported"},
        ),
    },
    {
        "provider": "openai",
        "model": "local",
        "today": layers(),
        "this_month": layers(
            provider_cache={"used": 5, "tokens_saved": 300, "status": "not_priced"},
            trimming={"status": "not_recorded"},
            stored_answers={
                "used": 2,
                "tokens_saved": 1200,
                "cost_saved": "0.002000",
                "status": "priced",
            },
        ),
    },
    {
        "provider": None,
        "model": "unpriced",
        "today": layers(),
        "this_month": layers(provider_cache={"used": 0, "status": "not_reported"}),
    },
]


# USE-16 (task 015-08) `keeplane usage` shows savings per layer, by provider and
# model, with "not priced", "not reported", "not recorded" and "estimate" shown.
def test_use_16_the_savings_section(server, monkeypatch, capsys):
    server.answer = with_savings(SAVINGS_ROWS)
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server) == 0
    out = capsys.readouterr().out
    section = out[out.index("Savings this month") :]
    lines = section.splitlines()
    assert lines[0] == "Savings this month, by provider and model."
    flat = [" ".join(line.split()) for line in lines[2:]]
    assert flat[0] == "Provider Model Layer Used Tokens saved Cost saved"
    assert flat[1:7] == [
        "anthropic cloud Provider cache 40 900,000 $0.81",
        "Trimming 12 25,000 $0.025 (estimate)",
        "Recall 3 — not measured",
        "Tool-result cache 7 (2 misses) — not measured",
        "Stored answers — — not recorded",
        "Knowledge layers — — not reported",
    ]
    assert flat[7:19] == [
        "openai local Provider cache 5 300 not priced",
        "Trimming — — not recorded",
        "Recall — — —",
        "Tool-result cache — — —",
        "Stored answers 2 1,200 $0.002",
        "Knowledge layers — — —",
        "not recorded unpriced Provider cache 0 — not reported",
        "Trimming — — —",
        "Recall — — —",
        "Tool-result cache — — —",
        "Stored answers — — —",
        "Knowledge layers — — —",
    ]
    assert flat[19:21] == ["", " ".join(usage.SAVINGS_NOTE.split())]


def test_use_16_json_carries_the_same_savings(server, monkeypatch, capsys):
    server.answer = with_savings(SAVINGS_ROWS)
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    assert json.loads(capsys.readouterr().out)["savings"] == SAVINGS_ROWS


def test_use_16_an_older_server_has_no_savings_section(server, monkeypatch, capsys):
    monkeypatch.setenv("TZ", "Europe/Berlin")
    assert keeplane_usage(monkeypatch, server) == 0
    assert "Savings" not in capsys.readouterr().out
    assert keeplane_usage(monkeypatch, server, "--json") == 0
    assert json.loads(capsys.readouterr().out)["savings"] is None


@pytest.mark.parametrize(
    "change",
    [
        lambda rows: rows[0]["this_month"]["trimming"].update(status="guessed"),
        lambda rows: rows[0]["this_month"]["trimming"].update(cost_saved="x"),
        lambda rows: rows[0]["this_month"]["trimming"].update(used=-1),
        lambda rows: rows[0]["this_month"].pop("recall"),
        lambda rows: rows[0].update(extra=1),
        lambda rows: rows[0].update(model=""),
        # A cost goes with a priced or estimated saving, and only with one.
        lambda rows: rows[0]["this_month"]["trimming"].update(cost_saved=None),
        lambda rows: rows[0]["this_month"]["recall"].update(cost_saved="0.100000"),
        lambda rows: rows[0]["this_month"]["trimming"].update(cost_saved=["1"]),
        lambda rows: rows[0]["this_month"]["trimming"].update(cost_saved=1.5),
        lambda rows: rows[0]["this_month"]["trimming"].update(status=["estimate"]),
        lambda rows: rows[0]["this_month"]["trimming"].update(cost_partial="no"),
        lambda rows: rows[0].update(provider="mystery"),
        lambda rows: rows[0].update(provider=["anthropic"]),
        lambda rows: rows[0].update(model="a\x00b"),
    ],
)
def test_use_16_a_malformed_savings_list_is_refused(change):
    rows = json.loads(json.dumps(SAVINGS_ROWS))
    change(rows)
    with pytest.raises(ServerConnectionError):
        usage.checked(json.dumps(with_savings(rows)))


def test_use_16_the_savings_counts_go_with_the_report(server):
    project = str(uuid.uuid4())
    counts = {
        "big": {
            **NO_COUNTS,
            "requests": 5,
            "trimmed_chars": 4000,
            "trimmed_results": 3,
        },
        "small": {**NO_COUNTS, "requests": 1},
    }
    stats = {
        "recalls": 2,
        "cache_hits": {"read": 3, "search": 1},
        "cache_misses": {"read": 4},
    }
    assert (
        usage.report_turn(
            server.issuer,
            project,
            server.access,
            counts,
            provider_kind="anthropic",
            tool_stats=stats,
        )
        == ""
    )
    big, small = (row[2] for row in server.calls)
    assert big["model"] == "big" and small["model"] == "small"
    assert big["provider_kind"] == small["provider_kind"] == "anthropic"
    assert (big["trimmed_chars"], big["trimmed_results"]) == (4000, 3)
    # The turn's tool counts go once, with the model that made most requests.
    assert (big["recalls"], big["tool_cache_hits"], big["tool_cache_misses"]) == (
        2,
        4,
        4,
    )
    assert not {"recalls", "trimmed_chars"} & set(small)


def test_use_16_a_turn_answered_from_stored_answers_is_reported(server):
    counts = {
        "coder": {
            **NO_COUNTS,
            "stored_answer_hits": 2,
            "saved_input_tokens": 900,
            "saved_output_tokens": 40,
        },
        "idle": dict(NO_COUNTS),
    }
    assert (
        usage.report_turn(server.issuer, str(uuid.uuid4()), server.access, counts) == ""
    )
    (sent,) = (row[2] for row in server.calls)
    assert sent["model"] == "coder" and sent["requests"] == 0
    assert (
        sent["stored_answer_hits"],
        sent["saved_input_tokens"],
        sent["saved_output_tokens"],
    ) == (2, 900, 40)


def test_use_16_a_layer_that_was_on_and_did_nothing_is_a_recorded_zero(server):
    counts = {"coder": {**NO_COUNTS, "requests": 2}}
    kwargs = dict(provider_kind="anthropic")
    usage.report_turn(server.issuer, "p", server.access, counts, **kwargs)
    plain = server.calls[-1][2]
    assert not {"trimmed_chars", "stored_answer_hits", "recalls"} & set(plain)
    usage.report_turn(
        server.issuer, "p", server.access, counts, trimming=True, stored=True, **kwargs
    )
    sent = server.calls[-1][2]
    assert (sent["trimmed_chars"], sent["trimmed_results"]) == (0, 0)
    assert (sent["stored_answer_hits"], sent["saved_input_tokens"]) == (0, 0)
    # A count the relay made is kept, not reset.
    counts["coder"]["trimmed_chars"] = 40
    usage.report_turn(server.issuer, "p", server.access, counts, trimming=True)
    assert server.calls[-1][2]["trimmed_chars"] == 40


def test_use_16_unreadable_tool_stats_send_no_tool_counts(server):
    counts = {"coder": {**NO_COUNTS, "requests": 2}}
    usage.report_turn(server.issuer, "p", server.access, counts, tool_stats=None)
    assert "recalls" not in server.calls[-1][2]
    empty = {"recalls": 0, "cache_hits": {}, "cache_misses": {}}
    usage.report_turn(server.issuer, "p", server.access, counts, tool_stats=empty)
    assert server.calls[-1][2]["recalls"] == 0


def test_use_16_a_stored_answer_end_to_end(server, tmp_path):
    """The relay's replay counts reach the report, even with no model request."""
    from components.cli import usage_relay

    relay = usage_relay.Relay.__new__(usage_relay.Relay)
    import threading

    relay.lock = threading.Condition()
    relay.tally = usage_relay.Tally(relay.lock)
    relay.counts, relay.trims, relay.stored = relay.tally.counts, {}, {}
    relay.record_stored("coder", {"input_tokens": 900, "output_tokens": 40})
    relay.record_stored("coder", {"input_tokens": 100, "output_tokens": 10})
    rows = relay.usage()
    assert rows["coder"]["requests"] == 0
    assert usage.report_turn(server.issuer, "p", server.access, rows, stored=True) == ""
    sent = server.calls[-1][2]
    assert sent["requests"] == 0
    assert (
        sent["stored_answer_hits"],
        sent["saved_input_tokens"],
        sent["saved_output_tokens"],
    ) == (2, 1000, 50)
