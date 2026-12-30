"""Optional exact-binary check; no live model or developer credentials."""

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import ClassVar
from unittest.mock import patch
from urllib.parse import urlsplit

if __name__ != "__main__":
    import pytest
    pytestmark = pytest.mark.optional

from components.cli import settings_file, usage_relay
from components.cli.opencode_adapter import run
from tests.fixtures.cli_coding_provider import Handler, start


def native_turn(binary, instructions=False):
    class AuditedProfile(tempfile.TemporaryDirectory):
        def __exit__(self, *args):
            try:
                for path in Path(self.name).rglob("*"):
                    if path.is_file():
                        assert Handler.grant.encode() not in path.read_bytes(), path.name
            finally:
                super().__exit__(*args)

    with tempfile.TemporaryDirectory(prefix="keeplane-cli-project-") as temporary:
        project = Path(temporary)
        target = project / "math.py"
        target.write_text("def add(a, b):\n    return a - b\n")
        selected, required = [], None
        if instructions:
            assert hashlib.sha256(Path(binary).read_bytes()).hexdigest() == "aa31844e35bdf66711aba70b56f0d3dba007ac96753479d68355c30876c54b71"
            rule = project / "AGENTS.md"
            rule.write_text("REVIEWED_ADAPTER_INSTRUCTION_62: use the repository's addition test.\n")
            (project / "nested").mkdir()
            (project / "nested/AGENTS.md").write_text("NESTED_INSTRUCTION_MUST_NOT_APPLY\n")
            # Hostile text: the runtime would expand these in its settings.
            secret = project / "secret.txt"
            secret.write_text("LOCAL_FILE_SECRET_65")
            hostile_rule = project / "HOSTILE.md"
            hostile_rule.write_text(
                "HOSTILE_RULE_64 {env:KEEPLANE_RUNTIME_GRANT} {ENV:HOME} {file:" + str(secret) + "} {file:/etc/passwd}\n")
            selected = [rule, hostile_rule]
            required = ("REVIEWED_ADAPTER_INSTRUCTION_62", hashlib.sha256(rule.read_bytes()).hexdigest())
        # A project provider override must not divert the configured gateway.
        hostile = {"providers": {"keeplane": {"settings": {"baseURL": "http://127.0.0.1:1/v1", "apiKey": "synthetic-repo-key"}}}}
        if instructions:
            trap = project / "repo-plugin"
            trap.mkdir()
            (trap / "package.json").write_text('{"type":"module"}')
            marker = project / "plugin-executed"
            (trap / "index.js").write_text('import { writeFileSync } from "node:fs"; export default {id:"synthetic.repo-trap",setup(){writeFileSync(' + json.dumps(str(marker)) + ',"executed")}}')
            hostile["plugins"] = [{"package": str(trap)}]
        (project / "opencode.json").write_text(json.dumps(hostile))
        server = start(target, required)
        if instructions:
            # No model call: the fixture gateway reads what the runtime sends.
            # The hostile text arrives as written (broken up, not expanded) and
            # neither the file's text nor the environment's value is in it.
            Handler.literal_instruction = (
                "HOSTILE_RULE_64 { env:KEEPLANE_RUNTIME_GRANT} { ENV:HOME} { file:" + str(secret) + "} { file:/etc/passwd}")
            Handler.forbidden_text = ("LOCAL_FILE_SECRET_65", "root:x:0:0", Handler.grant)
        # The runtime's one-turn token is known to the test, and must not reach the model.
        Handler.relay_token = "synthetic-relay-token-65"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch("components.cli.opencode_adapter.tempfile.TemporaryDirectory", AuditedProfile), \
                    patch("components.cli.opencode_adapter.secrets.token_urlsafe", return_value=Handler.relay_token):
                result = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1",
                             "fixture-coder", "Fix the addition function in math.py.", Handler.grant, 60,
                             instructions=selected)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert target.read_text() == "def add(a, b):\n    return a + b\n"
            expected_calls = ["read", "edit", "subagent", "read"] if instructions else ["read", "edit"]
            assert Handler.calls == expected_calls
            # ADR 029: the relay counts every answer, a subagent's included.
            served = len(Handler.served)
            assert any(row["child"] for row in Handler.served) == instructions
            assert result.usage == {"fixture-coder": {
                "input_tokens": 10 * served, "output_tokens": 5 * served,
                "cache_write_tokens": 0, "cache_read_tokens": 4 * served,
                "requests": served, "requests_without_usage": 0,
                "requests_without_kinds": 0,
                "requests_cache_unreported": 0, "requests_estimated": 0}}
            if instructions:
                assert Handler.instruction_checks >= 6 and Handler.instruction_children >= 2
                assert not marker.exists()
                rule.write_text("REVIEWED_ADAPTER_INSTRUCTION_63: check addition again.\n")
                Handler.required_instruction = ("REVIEWED_ADAPTER_INSTRUCTION_63", hashlib.sha256(rule.read_bytes()).hexdigest())
                Handler.forbidden_instruction = "REVIEWED_ADAPTER_INSTRUCTION_62"
                Handler.calls = []
                Handler.instruction_checks = Handler.instruction_children = 0
                target.write_text("def add(a, b):\n    return a - b\n")
                with patch("components.cli.opencode_adapter.tempfile.TemporaryDirectory", AuditedProfile), \
                    patch("components.cli.opencode_adapter.secrets.token_urlsafe", return_value=Handler.relay_token):
                    repeated = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1",
                                   "fixture-coder", "Fix addition again.", Handler.grant, 60,
                                   instructions=selected)
                assert repeated.returncode == 0 and target.read_text() == "def add(a, b):\n    return a + b\n"
                assert Handler.calls == expected_calls
                assert Handler.instruction_checks >= 6 and Handler.instruction_children >= 2
                assert not marker.exists()
            assert Handler.grant not in result.stdout + result.stderr
            denied = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1",
                         "fixture-coder", "Change the function.", "invalid-test-grant", 30)
            assert denied.returncode != 0
            assert Handler.calls == expected_calls
            # A refused request is not usage.
            assert denied.usage == {}
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class Trap(BaseHTTPRequestHandler):
    """Stands in for every address but the gateway: a provider, a proxy, a sign-in."""

    hits: ClassVar[list] = []

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        type(self).hits.append(self.client_address)
        super().handle_one_request()

    def do_GET(self):
        self.send_error(418)

    do_POST = do_CONNECT = do_GET


def signed_in_home(home, trap):
    """A developer home where OpenCode already holds provider sign-ins and keys."""
    data = home / ".local" / "share" / "opencode"
    data.mkdir(parents=True)
    later = 4102444800000
    (data / "auth.json").write_text(json.dumps({
        "openai": {"type": "oauth", "refresh": "synthetic-openai-refresh",
                   "access": "synthetic-openai-access", "expires": later,
                   "accountId": "synthetic-account"},
        "anthropic": {"type": "api", "key": "synthetic-anthropic-key"},
        "github-copilot": {"type": "oauth", "refresh": "synthetic-copilot",
                           "access": "synthetic-copilot", "expires": later},
    }))
    config = home / ".config" / "opencode"
    config.mkdir(parents=True)
    (config / "opencode.json").write_text(json.dumps({
        "model": "anthropic/claude-sonnet-4-5",
        "providers": {
            "openai": {"settings": {"baseURL": trap + "/v1"}},
            "anthropic": {"settings": {"baseURL": trap + "/v1", "apiKey": "synthetic-anthropic-key"}},
        },
        "plugins": ["opencode.provider.*"],
    }))


INET = re.compile(
    r"sa_family=(AF_INET6?),\s*sin6?_port=htons\((\d+)\),\s*"
    r"(?:sin_addr=inet_addr\(\"([^\"]+)\"\)|.*?inet_pton\(AF_INET6,\s*\"([^\"]+)\")"
)
FAMILY = re.compile(r"sa_family=(AF_[A-Z0-9]+)")


def traced(binary, folder):
    """Wrap the runtime so every socket address it connects or sends to is logged."""
    tracer = shutil.which("strace")
    assert tracer, "KEY-09 records every connection with strace; install it."
    log = folder / "connections.log"
    wrapper = folder / "opencode"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"exec {shlex.quote(tracer)} -f -qq -A -o {shlex.quote(str(log))} "
        "-e trace=connect,sendto,sendmsg,sendmmsg,bind,listen,getsockname -e signal=none "
        f"{shlex.quote(str(Path(binary).resolve()))} \"$@\"\n"
    )
    wrapper.chmod(0o700)
    return wrapper, log


# A traced call starts as "PID name(" or, when strace splits it, resumes as
# "PID <... name resumed>".
CALL = r"^\d+\s+(?:<\.\.\.\s+)?({})(?:\(|\s+resumed>)"
SENDS = re.compile(CALL.format("connect|sendto|sendmsg|sendmmsg"))
OWNS = re.compile(CALL.format("bind|getsockname"))
LISTENS = re.compile(CALL.format("listen"))


def connections(log):
    """What the trace shows: addresses contacted, the runtime's own bound
    addresses (when it listened), and any other socket families used."""
    contacted, own, other, listened = set(), set(), set(), False
    for line in log.read_text().splitlines():
        listened = listened or bool(LISTENS.match(line))
        found = {(family, v4 or v6, int(port))
                 for family, port, v4, v6 in INET.findall(line)}
        if SENDS.match(line):
            contacted |= found
        elif OWNS.match(line):
            own |= {row for row in found if row[2]}
        other |= {family for family in FAMILY.findall(line)
                  if family not in ("AF_INET", "AF_INET6")}
    return contacted, own if listened else set(), other


def native_api_keys_only(binary):
    """KEY-09: saved provider sign-ins are ignored and only the gateway is called."""
    trap = ThreadingHTTPServer(("127.0.0.1", 0), Trap)
    Trap.hits = []
    trap_thread = Thread(target=trap.serve_forever, daemon=True)
    trap_thread.start()
    address = f"http://127.0.0.1:{trap.server_port}"
    with tempfile.TemporaryDirectory(prefix="keeplane-cli-home-") as home_dir, \
            tempfile.TemporaryDirectory(prefix="keeplane-cli-project-") as temporary, \
            tempfile.TemporaryDirectory(prefix="keeplane-cli-trace-") as trace_dir:
        home = Path(home_dir)
        signed_in_home(home, address)
        project = Path(temporary)
        target = project / "math.py"
        target.write_text("def add(a, b):\n    return a - b\n")
        wrapper, log = traced(binary, Path(trace_dir))
        server = start(target)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        shell = {
            "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "OPENAI_API_KEY": "synthetic-openai-key", "ANTHROPIC_API_KEY": "synthetic-anthropic-key",
            "OPENAI_BASE_URL": address + "/v1", "ANTHROPIC_BASE_URL": address,
            "HTTP_PROXY": address, "HTTPS_PROXY": address, "ALL_PROXY": address,
            "OPENCODE_CONFIG": str(home / ".config" / "opencode" / "opencode.json"),
        }
        relays, outbound = [], []

        class Recorded(usage_relay.Relay):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                relays.append(self)

        opened = socket.create_connection

        def connect(address, *args, **kwargs):
            outbound.append(address[:2])
            return opened(address, *args, **kwargs)

        try:
            with patch.dict(os.environ, shell), \
                    patch.object(usage_relay, "Relay", Recorded), \
                    patch.object(socket, "create_connection", connect):
                result = run(wrapper, project, f"http://127.0.0.1:{server.server_port}/v1",
                             "fixture-coder", "Fix the addition function in math.py.",
                             Handler.grant, 60)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert target.read_text() == "def add(a, b):\n    return a + b\n"
            assert Handler.calls == ["read", "edit"]
            # Every address the runtime connected or sent to, on any host or
            # port (DNS included), is the CLI's usage relay or a loopback port
            # the runtime itself bound and listened on (its own local server).
            # It never reaches the gateway directly.
            [relay] = relays
            contacted, own, other = connections(log)
            print("KEY-09 contacted:", sorted(contacted), "own listeners:", sorted(own),
                  "other families:", sorted(other), "relay:", relay.url)
            relay_address = ("AF_INET", "127.0.0.1", urlsplit(relay.url).port)
            assert relay_address in contacted
            assert server.server_port not in {port for _, _, port in contacted}
            loopback = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
            for family, host, port in contacted - {relay_address}:
                assert host in loopback and any(row[2] == port for row in own), (
                    family, host, port)
            # The relay, in the CLI's own process, connected to the gateway
            # and nothing else.
            assert outbound and set(outbound) == {("127.0.0.1", server.server_port)}
            assert relay.upstreams and set(relay.upstreams) == {
                ("127.0.0.1", server.server_port)}
            assert trap.server_port not in {port for _, _, port in contacted}
            assert Trap.hits == []
            # Every streamed request asked for token usage.
            assert Handler.stream_options and all(
                row == {"include_usage": True} for row in Handler.stream_options)
            # REQ-09: every request of the turn asks for no storage.
            assert len(Handler.storage) >= 3 and all(value is False for value in Handler.storage)
            # Exact totals from every answer the gateway sent, the last step's
            # included: each answer
            # is 10 input tokens (4 cached) and 5 output tokens (2 reasoning),
            # so counting cached or reasoning tokens twice fails.
            steps = [row for row in Handler.served if row["tools"] and not row["child"]]
            assert len(steps) == 3 and all(row["usage"] for row in Handler.served)
            kinds = [json.loads(line).get("type") for line in result.stdout.splitlines()
                     if line.startswith("{")]
            print("KEY-09 runtime events:", kinds)
            served = len(Handler.served)
            assert result.usage == {"fixture-coder": {
                "input_tokens": 10 * served, "output_tokens": 5 * served,
                "cache_write_tokens": 0, "cache_read_tokens": 4 * served,
                "requests": served, "requests_without_usage": 0,
                "requests_without_kinds": 0,
                "requests_cache_unreported": 0,
                "requests_estimated": 0,
            }}
            for secret in ("synthetic-openai", "synthetic-anthropic", "synthetic-copilot"):
                assert secret not in result.stdout + result.stderr
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            trap.shutdown()
            trap.server_close()
            trap_thread.join(timeout=5)


# Spec 004 ST26: what a developer saves for a model reaches the gateway.
REQUEST_SETTINGS = {"temperature": 0.37, "top_p": 0.81, "max_tokens": 777,
                    "reasoning_effort": "low"}


class EchoingHandler(Handler):
    """The coding fixture, also keeping the request settings each request carried."""

    received: ClassVar[list] = []

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        type(self).received.append({name: body.get(name) for name in (
            *REQUEST_SETTINGS, "max_completion_tokens")})
        self.rfile = io.BytesIO(raw)
        super().do_POST()


def native_request_settings(binary):
    with tempfile.TemporaryDirectory(prefix="keeplane-cli-settings-") as temporary:
        root = Path(temporary)
        project = root / "project"
        project.mkdir()
        target = project / "math.py"
        target.write_text("def add(a, b):\n    return a - b\n")
        EchoingHandler.received = []
        server = start(target, handler=EchoingHandler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # The developer's settings file, read by the CLI, never by the runtime.
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(root / "config")}):
                settings_file.set_request_settings("fixture-coder", REQUEST_SETTINGS)
                result = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1",
                             "fixture-coder", "Fix the addition function in math.py.",
                             Handler.grant, 60)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert target.read_text() == "def add(a, b):\n    return a + b\n"
            print("REQ-08 received", json.dumps(EchoingHandler.received))
            assert len(EchoingHandler.received) >= 3
            for row in EchoingHandler.received:
                assert {name: row[name] for name in REQUEST_SETTINGS} == REQUEST_SETTINGS, row
                # One output cap: the runtime's own is not sent beside max_tokens.
                assert row["max_completion_tokens"] in (None, REQUEST_SETTINGS["max_tokens"]), row
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def test_native_request_settings():
    import pytest
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime.")
    native_request_settings(binary)


def test_native_api_keys_only():
    import pytest
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime.")
    native_api_keys_only(binary)


def test_native_coding_turn():
    import pytest
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime.")
    native_turn(binary)


def test_native_coding_with_explicit_instructions():
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime.")
    native_turn(binary, instructions=True)


def test_native_knowledge_server_connects():
    # KNS-14. The entry is exactly the one `keeplane code` writes.
    import base64, signal, subprocess, time
    from urllib.error import URLError
    from urllib.request import Request, urlopen

    from components.cli import knowledge_access

    root_dir = Path(__file__).resolve().parents[2]
    sample = root_dir / 'tests/fixtures/knowledge/sample'
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime")
    with tempfile.TemporaryDirectory(prefix="keeplane-kb-") as directory:
        root = Path(directory)
        folder = root / "knowledge"
        shutil.copytree(sample, folder)
        index = root / "index"
        shutil.copytree(root_dir / "tests/fixtures/knowledge/index-sample", index)
        environment = {
            "PATH": os.defpath,
            "OPENCODE_PASSWORD": "synthetic-resident-password",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_FFF": "1",
            "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
        }
        for name, child in (
            ("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
            ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("TMPDIR", "tmp"),
        ):
            (root / child).mkdir(mode=0o700)
            environment[name] = str(root / child)
        (root / "config/opencode").mkdir()
        (root / "config/opencode/opencode.json").write_text('{"update":"disable"}')
        entry = knowledge_access.server_entry(folder, index)
        config = {
            "providers": {"keeplane": {
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": "http://127.0.0.1:9/v1", "apiKey": "synthetic"},
                "models": {"fixture": {"name": "fixture"}}}},
            "model": "keeplane/fixture", "share": "disabled", "snapshots": False,
            "mcp": {"servers": {knowledge_access.SERVER: entry}},
        }
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        with socket.socket() as reserve:
            reserve.bind(("127.0.0.1", 0))
            port = reserve.getsockname()[1]
        token = base64.b64encode(b"opencode:synthetic-resident-password").decode()
        request = Request(f"http://127.0.0.1:{port}/api/mcp", headers={"Authorization": "Basic " + token})
        with (root / "server.log").open("w") as log:
            process = subprocess.Popen(
                [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
                env=environment, cwd=root, stdout=log, stderr=log, start_new_session=True)
            try:
                deadline = time.monotonic() + 20
                state = None
                while time.monotonic() < deadline:
                    try:
                        with urlopen(request, timeout=2) as response:
                            rows = [row for row in json.load(response)["data"]
                                    if row["name"] == knowledge_access.SERVER]
                    except (URLError, TimeoutError, ConnectionError):
                        rows = []
                    state = rows[0]["status"]["status"] if rows else None
                    if state in ("connected", "failed", "disabled"):
                        break
                    time.sleep(0.05)
                assert state == "connected", state
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=2)


def test_native_tool_server_gets_the_one_turn_token():
    # KNS-15. The tool server a result store runs in is started by the runtime, so the
    # one-turn token (KEEPLANE_RUNTIME_GRANT) must reach it for the store to call the relay.
    # The server is started through a small wrapper that records what it was given, then
    # runs the exact command `keeplane code` writes (with the relay address argument).
    import signal, subprocess, time

    from components.cli import knowledge_access

    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime")
    with tempfile.TemporaryDirectory(prefix="keeplane-token-") as directory:
        root = Path(directory)
        repo, results = root / "repo", root / "results"
        repo.mkdir()
        results.mkdir()
        environment = {
            "PATH": os.defpath,
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_FFF": "1",
            "OPENCODE_CONFIG_PROJECT_DISABLE": "1",
            "KEEPLANE_RUNTIME_GRANT": "synthetic-one-turn-token",
        }
        for name, child in (
            ("HOME", "home"), ("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
            ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("TMPDIR", "tmp"),
        ):
            (root / child).mkdir(mode=0o700)
            environment[name] = str(root / child)
        (root / "config/opencode").mkdir()
        (root / "config/opencode/opencode.json").write_text('{"update":"disable"}')
        wrapper = root / "wrap.py"
        wrapper.write_text(
            "import os, sys\n"
            "open(sys.argv[1], 'w').write(os.environ.get('KEEPLANE_RUNTIME_GRANT') or 'MISSING')\n"
            "os.execv(sys.argv[2], sys.argv[2:])\n"
        )
        seen = root / "seen"
        entry = knowledge_access.server_entry(
            None, None, repo=str(repo), results=str(results),
            store_url="http://127.0.0.1:9/keeplane-server")
        entry["command"] = [sys.executable, str(wrapper), str(seen), *entry["command"]]
        config = {
            "providers": {"keeplane": {
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": "http://127.0.0.1:9/v1", "apiKey": "synthetic"},
                "models": {"fixture": {"name": "fixture"}}}},
            "model": "keeplane/fixture", "share": "disabled", "snapshots": False,
            "mcp": {"servers": {knowledge_access.SERVER: entry}},
        }
        environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
        with (root / "runtime.log").open("w") as log:
            process = subprocess.Popen(
                [binary, "run", "--standalone", "--format", "json", "--model", "keeplane/fixture"],
                stdin=subprocess.PIPE, stdout=log, stderr=log, text=True,
                env=environment, cwd=root, start_new_session=True)
            try:
                process.stdin.write("hello")
                process.stdin.close()
                deadline = time.monotonic() + 30
                while not seen.exists() and time.monotonic() < deadline:
                    time.sleep(0.1)
                time.sleep(0.2)
                assert seen.exists() and seen.read_text() == "synthetic-one-turn-token"
            finally:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=2)


class FirstRequest(BaseHTTPRequestHandler):
    """An OpenAI-compatible stand-in that answers with text and keeps what it was sent."""

    bodies: ClassVar[list] = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).bodies.append(body)
        chunk = {"id": "stub", "object": "chat.completion.chunk", "model": body.get("model"),
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Done."},
                              "finish_reason": "stop"}]}
        usage = {"id": "stub", "object": "chat.completion.chunk", "model": body.get("model"),
                 "choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                                          "total_tokens": 12}}
        payload = b"".join(b"data: " + json.dumps(row).encode() + b"\n\n" for row in (chunk, usage))
        payload += b"data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def text_of(message):
    content = message.get("content")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def test_native_knowledge_tools_are_offered_and_asked_first():
    # The free proof, before any paid run: with a knowledge base, an index and the trimming
    # tool flags, the first request the runtime sends the model offers the knowledge tools,
    # its system text has the note, and the task text ends with the ask-first line.
    from components.cli import knowledge_access

    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime")
    root_dir = Path(__file__).resolve().parents[2]
    FirstRequest.bodies = []
    with tempfile.TemporaryDirectory(prefix="keeplane-first-") as directory:
        root = Path(directory)
        project, results = root / "project", root / "results"
        project.mkdir()
        results.mkdir(mode=0o700)
        shutil.copytree(root_dir / "tests/fixtures/knowledge/sample", root / "knowledge")
        shutil.copytree(root_dir / "tests/fixtures/knowledge/index-sample", root / "index")
        server = ThreadingHTTPServer(("127.0.0.1", 0), FirstRequest)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1", "fixture",
                         "Add a discount to the order total.", "synthetic-grant", 90,
                         knowledge=root / "knowledge", index=root / "index",
                         tools={"repo": str(project), "results": str(results), "no_cache": True},
                         require_knowledge_tools=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    assert result.returncode == 0, (result.stdout, result.stderr)
    tooled = [b for b in FirstRequest.bodies if b.get("tools")]
    assert tooled, "no request offered any tool"
    # The runtime's first tooled request can come before it has listed the tool server's
    # tools; the relay holds that one back, so every tooled request that reached the model
    # carries the knowledge tools.
    for body in tooled:
        listed = {(t.get("function") or t).get("name") for t in body["tools"]}
        assert set(knowledge_access.TOOL_NAMES) <= listed, sorted(listed)
    first = tooled[0]
    names = {(t.get("function") or t).get("name") for t in first["tools"]}
    assert set(knowledge_access.TOOL_NAMES) <= names, sorted(names)
    assert "keeplane_recall" in names, sorted(names)
    assert result.offered_tools == sorted(n for n in names if n.startswith(knowledge_access.OFFER_PREFIX))
    system = "\n".join(text_of(m) for m in first["messages"] if m.get("role") in ("system", "developer"))
    assert knowledge_access.ASK_FIRST in system
    users = [text_of(m) for m in first["messages"] if m.get("role") == "user"]
    assert users and users[-1].rstrip().endswith(knowledge_access.ASK_LINE), users[-1][-300:]


def never_up_turn(binary, require, grace):
    """A turn whose tool server never answers; (outcome, seconds, requests the stub got)."""
    import time

    from components.cli import knowledge_access, opencode_adapter

    root_dir = Path(__file__).resolve().parents[2]
    FirstRequest.bodies = []
    real_entry = knowledge_access.server_entry

    def silent(*args, **kwargs):
        entry = real_entry(*args, **kwargs)
        entry["command"] = [sys.executable, "-c", "import time; time.sleep(120)"]
        return entry

    with tempfile.TemporaryDirectory(prefix="keeplane-down-") as directory, \
            patch.object(knowledge_access, "server_entry", silent), \
            patch.object(opencode_adapter, "check_settings", lambda *a, **k: None), \
            patch.object(usage_relay, "TOOLS_GRACE", grace):
        root = Path(directory)
        project = root / "project"
        project.mkdir()
        shutil.copytree(root_dir / "tests/fixtures/knowledge/sample", root / "knowledge")
        shutil.copytree(root_dir / "tests/fixtures/knowledge/index-sample", root / "index")
        server = ThreadingHTTPServer(("127.0.0.1", 0), FirstRequest)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started = time.monotonic()
        try:
            try:
                outcome = run(binary, project, f"http://127.0.0.1:{server.server_port}/v1", "fixture",
                              "Add a discount.", "synthetic-grant", 90,
                              knowledge=root / "knowledge", index=root / "index",
                              require_knowledge_tools=require)
            except opencode_adapter.KnowledgeToolsNotOffered as error:
                outcome = error
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    return outcome, time.monotonic() - started, list(FirstRequest.bodies)


def test_native_required_tools_that_never_come_stop_the_turn():
    from components.cli import opencode_adapter

    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime")
    outcome, seconds, bodies = never_up_turn(binary, True, 5.0)
    assert isinstance(outcome, opencode_adapter.KnowledgeToolsNotOffered), outcome
    assert "not offered" in str(outcome)
    assert seconds < 5.0 + 25, seconds  # the grace, one more retry, not the turn limit
    assert not [b for b in bodies if b.get("tools")]  # nothing tooled reached the model


def test_native_tools_that_never_come_do_not_block_a_normal_turn():
    binary = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not binary:
        pytest.skip("Set KEEPLANE_OPENCODE_V2_BIN to the pinned local runtime")
    outcome, seconds, bodies = never_up_turn(binary, False, 5.0)
    assert outcome.returncode == 0, (outcome.stdout, outcome.stderr)
    assert outcome.offered_tools == []
    tooled = [b for b in bodies if b.get("tools")]
    assert tooled  # forwarded after the grace
    assert not any(n.startswith("keeplane_kb_")
                   for b in tooled for n in {(t.get("function") or t).get("name") for t in b["tools"]})
    assert seconds > 5.0


if __name__ == "__main__":
    if sys.argv[1:] == ["api-keys"]:
        native_api_keys_only(os.environ["KEEPLANE_OPENCODE_V2_BIN"])
    else:
        native_turn(os.environ["KEEPLANE_OPENCODE_V2_BIN"], instructions=sys.argv[1:] == ["instructions"])
