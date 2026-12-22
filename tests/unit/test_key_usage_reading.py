"""The key's own usage reading: the setting's checks, the worker and the source.

Cases KUR-01 to KUR-10 and KUR-23 to KUR-31, KUR-33 and KUR-32 in key-usage-reading-cases.md. Every request goes to a local
HTTPS stub; nothing reaches a real provider. The stub's certificate is trusted only by
the worker's own process, through SSL_CERT_FILE.
"""

import datetime
import json
import logging
import os
import ssl
import subprocess
import sys
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from common import cost_source
from common.outbound import key_usage_http
from model_registry import cost_key_usage
from model_registry.resolved_keys import ResolvedProviderKey

from tests.support import cost_source_kit as kit

KEY = "sk-sentinel-0123456789abcdef"
GOOD = {"path": "/key", "usage_field": "data.usage", "limit_field": "data.limit"}
ANSWER = {"data": {"usage": 1.25, "limit": 10}}


def certificate(folder, name="good", names="DNS:localhost,IP:127.0.0.1"):
    """A self-signed certificate and key, made with the openssl command line."""
    cert, key = folder / (name + ".pem"), folder / (name + "-key.pem")
    command = [
        "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
        "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=" + names,
        "-keyout", str(key), "-out", str(cert),
    ]  # fmt: skip
    try:
        done = subprocess.run(command, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pytest.fail("These tests need the openssl command line program to make a certificate")
    if done.returncode != 0:
        pytest.fail("openssl could not make the test certificate")
    return cert, key


class Stub(ThreadingHTTPServer):
    daemon_threads = True


def new_state():
    return SimpleNamespace(
        seen=[],
        status=200,
        type="application/json",
        body=json.dumps(ANSWER).encode(),
        headers={},
        delay=0,
        drip=False,
        workers=[],
        argv=[],
        environ=[],
        raw=[],
    )


def serve(state, cert, key):
    """Start a TLS stub on a free port; ``state`` says what it answers and what it saw."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.seen.append((self.path, dict(self.headers)))
            state.raw.append([(k, v) for k, v in self.headers.items()])
            for pid in list(state.workers):
                for name, found in (("cmdline", state.argv), ("environ", state.environ)):
                    try:
                        found.append(Path("/proc/%d/%s" % (pid, name)).read_bytes())
                    except OSError:
                        pass
            if state.delay:
                threading.Event().wait(state.delay)
            try:
                if state.drip:
                    # One byte a second, headers first: no single read ever times out.
                    for byte in b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n":
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        threading.Event().wait(0.7)
                    return
                self.send_response(state.status)
                self.send_header("Content-Type", state.type)
                self.send_header("Content-Length", str(len(state.body)))
                for name, value in state.headers.items():
                    self.send_header(name, value.replace("{port}", str(state.port)))
                self.end_headers()
                self.wfile.write(state.body)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    server = Stub(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    state.port = server.server_address[1]
    state.url = "https://localhost:%d/v1" % state.port
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    ).start()
    return server


@pytest.fixture
def stub(tmp_path, monkeypatch):
    cert, key = certificate(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    state = new_state()
    server = serve(state, cert, key)
    real = subprocess.Popen

    def watched(*args, **options):
        process = real(*args, **options)
        state.workers.append(process.pid)
        state.args = args
        state.options = options
        state.process = process
        return process

    monkeypatch.setattr(subprocess, "Popen", watched)
    state.certs = tmp_path
    yield state
    server.shutdown()
    server.server_close()


def connection(stub, reading=GOOD, base_url=None, key=KEY, kind=None):
    return cost_source.Connection(
        base_url=base_url or stub.url,
        usage_reading=reading,
        key=lambda: ResolvedProviderKey(key),
    )


def fetch(stub, **changes):
    return cost_key_usage.fetch(connection(stub, **changes), timeout=3)


# KUR-01 The setting: each refusal.
@pytest.mark.parametrize(
    "reading",
    [
        {"usage_field": "data.usage"},
        {"path": "/key"},
        {"path": "key", "usage_field": "a"},
        {"path": "//evil/key", "usage_field": "a"},
        {"path": "/@evil/key", "usage_field": "a"},
        {"path": "/a/../key", "usage_field": "a"},
        {"path": "/key?x=1", "usage_field": "a"},
        {"path": "/key#top", "usage_field": "a"},
        {"path": "/k ey", "usage_field": "a"},
        {"path": "/" + "a" * 200, "usage_field": "a"},
        {"path": "/key", "usage_field": "a.b.c.d.e"},
        {"path": "/key", "usage_field": "a..b"},
        {"path": "/key", "usage_field": ""},
        {"path": "/key", "usage_field": "a-b"},
        {"path": "/key", "usage_field": "a" * 41},
        {"path": "/key", "usage_field": 5},
        {"path": "/key", "usage_field": "a", "limit_field": "x y"},
        {"path": "/key", "usage_field": "a", "extra": 1},
        "text",
        [],
        7,
        {},
    ],
)
def test_kur_01_a_bad_setting_is_refused(reading):
    assert cost_key_usage.setting_refusal(reading, True, "https://p.test/v1", "openai")


def test_kur_01_a_good_setting_and_its_places():
    refuse = cost_key_usage.setting_refusal
    for reading in (GOOD, {"path": "/api/v1/key", "usage_field": "usage"}):
        assert refuse(reading, True, "https://p.test/v1", "openai_compatible") is None
        assert refuse(reading, True, "https://p.test/v1", "openai") is None
    assert refuse(None, False, "http://x", "anthropic") is None
    assert refuse(GOOD, False, "https://p.test", "openai")  # no key
    assert refuse(GOOD, True, "http://p.test", "openai")  # not https
    assert refuse(GOOD, True, "https://p.test", "anthropic")  # another key header


# KUR-02 A good answer, with and without a limit.
def test_kur_02_a_reading(stub):
    found, reason = fetch(stub)
    assert reason == "ok"
    assert found.usage_usd == Decimal("1.25") and found.limit_usd == Decimal(10)
    assert found.lag_seconds is None and found.taken_at.tzinfo is not None
    path, headers = stub.seen[0]
    assert path == "/key" and headers["Authorization"] == "Bearer " + KEY
    assert sorted(h.lower() for h in headers) == [
        "accept",
        "authorization",
        "host",
    ] or {"authorization"} <= {h.lower() for h in headers}


@pytest.mark.parametrize(
    "answer,reading,limit",
    [
        ({"data": {"usage": 3}}, GOOD, None),
        ({"data": {"usage": 3, "limit": None}}, GOOD, None),
        ({"data": {"usage": 3, "limit": 4}}, {**GOOD, "limit_field": None}, None),
        ({"usage": 0.5}, {"path": "/key", "usage_field": "usage"}, None),
        ({"data": {"usage": 0, "limit": 0}}, GOOD, Decimal(0)),
    ],
)
def test_kur_02_a_limit_may_be_absent(stub, answer, reading, limit):
    stub.body = json.dumps(answer).encode()
    found, _ = fetch(stub, reading=reading)
    assert found is not None and found.limit_usd == limit


# KUR-03 No redirect is followed, and the key goes nowhere else.
def test_kur_03_a_redirect_is_refused_and_the_key_stays(stub):
    stub.status = 302
    stub.headers = {"Location": "https://127.0.0.1:{port}/elsewhere"}
    assert fetch(stub) == (None, "not_ok")
    assert [path for path, _ in stub.seen] == ["/key"]


# KUR-04 Anything but a plain 200 answer is no reading.
@pytest.mark.parametrize(
    "setup,reason",
    [
        ({"status": 401}, "not_ok"),
        ({"status": 500}, "not_ok"),
        ({"status": 204, "body": b""}, "not_ok"),
        ({"body": b"x" * 70000}, "too_large"),
        ({"body": b"not json"}, "not_json"),
        ({"type": "text/html"}, "not_json"),
        ({"body": b'{"data": {"usage": NaN}}'}, "not_json"),
        ({"body": b'{"data": {"usage": Infinity}}'}, "not_json"),
        ({"body": b'{"data": {"usage": 1e999}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": 1e-400}}'}, "no_usage"),
        ({"body": b"[]"}, "no_usage"),
        ({"body": b'{"data": 1}'}, "no_usage"),
        ({"body": b'{"other": {"usage": 1}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": -1}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": true}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": "1.5"}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": null}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": [1]}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": 1, "limit": -2}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": 1, "limit": false}}'}, "no_usage"),
        ({"body": b'{"data": {"usage": 1, "limit": "9"}}'}, "no_usage"),
    ],
)
def test_kur_04_a_bad_answer_gives_no_reading(stub, setup, reason):
    for name, value in setup.items():
        setattr(stub, name, value)
    assert fetch(stub) == (None, reason)


def test_kur_04_a_slow_answer_times_out(stub):
    stub.delay = 3
    found = cost_key_usage.fetch(connection(stub), timeout=1)
    assert found[0] is None and found[1] in ("unreachable", "timeout")


def test_kur_04_nothing_listening_gives_no_reading(stub):
    other = connection(stub, base_url="https://localhost:1/v1")
    assert cost_key_usage.fetch(other, timeout=2) == (None, "unreachable")


# KUR-05 Another host or a query is refused, before any contact.
@pytest.mark.parametrize(
    "reading",
    [
        {"path": "//evil.test/key", "usage_field": "a"},
        {"path": "@evil.test/key", "usage_field": "a"},
        {"path": "/@evil.test", "usage_field": "a"},
        {"path": "/../key", "usage_field": "a"},
        {"path": "/key?host=evil", "usage_field": "a"},
        {"path": "/key#x", "usage_field": "a"},
        {"path": "https://evil.test/key", "usage_field": "a"},
    ],
)
def test_kur_05_a_path_cannot_leave_the_host_at_fetch_time(stub, reading):
    assert fetch(stub, reading=reading) == (None, "invalid_request")
    assert stub.seen == []


@pytest.mark.parametrize(
    "address",
    [
        "http://localhost:1/v1",
        "ftp://localhost/v1",
        "https://user:pass@localhost/v1",
        "https:///v1",
        "localhost",
        None,
    ],
)
def test_kur_05_only_an_https_address_is_used(stub, address):
    other = connection(stub, base_url=address)
    other = cost_source.Connection(
        base_url=address, usage_reading=GOOD, key=other.key
    )
    assert cost_key_usage.fetch(other, timeout=2) == (None, "invalid_request")
    assert stub.seen == []


def test_kur_05_the_worker_checks_again(stub):
    for bad in ("//evil", "/a/../b", "/k?x", "key"):
        code, _, _ = key_usage_http.fetch(
            {
                "host": "localhost",
                "port": stub.port,
                "path": bad,
                "usage_field": "a",
                "key": KEY,
            }
        )
        assert code == 2
    code, _, _ = key_usage_http.fetch(
        {"host": "evil.test/x", "port": 443, "path": "/k", "usage_field": "a", "key": KEY}
    )
    assert code == 2 and stub.seen == []


# KUR-06 No key, an unreadable key, or no setting gives no reading and no contact.
def test_kur_06_missing_pieces_give_none(stub):
    assert fetch(stub, reading=None) == (None, "invalid_request")
    no_key = cost_source.Connection(base_url=stub.url, usage_reading=GOOD)
    assert cost_key_usage.fetch(no_key) == (None, "invalid_request")

    def broken():
        raise OSError("secret-path-text")

    gone = cost_source.Connection(base_url=stub.url, usage_reading=GOOD, key=broken)
    assert cost_key_usage.fetch(gone) == (None, "key_unavailable")
    assert stub.seen == []


# KUR-07 The key is never in an output, a log, a repr, argv or the environment.
def test_kur_07_the_key_goes_only_to_the_provider(stub, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    one = connection(stub)
    source = cost_key_usage.KeyUsageEndpoint()
    found = source.reading(one)
    assert found is not None
    stub.status = 500
    assert source.reading(one) is None
    stub.body = b"not json " + KEY.encode()
    stub.status = 200
    assert source.reading(one) is None
    out = capfd.readouterr()
    for text in (
        out.out,
        out.err,
        caplog.text,
        repr(one),
        str(one),
        repr(found),
        repr(one.key()),
        str(one.key()),
    ):
        assert KEY not in text
    assert stub.argv and stub.environ
    assert all(KEY.encode() not in blob for blob in stub.argv + stub.environ)
    assert all(KEY not in part for part in stub.args[0])
    assert one == connection(stub)
    assert one == cost_source.Connection(
        base_url=stub.url, usage_reading=GOOD, key=lambda: ResolvedProviderKey("other-key-123456")
    )


# KUR-08 The source passes the conformance kit.
def test_kur_08_the_source_passes_the_kit(stub):
    source = cost_key_usage.KeyUsageEndpoint()
    assert kit.check(source, {2: [(connection(stub),), (connection(stub, reading=None),)]})
    assert source.answers == {cost_source.READING}


# KUR-09 The source is registered, and its id is reserved on both sides.
def test_kur_09_registered_and_reserved():
    from common import cost_sources
    from components.cli import cost_source as cli_interface

    cost_sources.reset()
    try:
        assert cost_sources.get("key-usage-endpoint").answers == {cost_source.READING}
    finally:
        cost_sources.reset()
    for module in (cost_source, cli_interface):
        assert "key-usage-endpoint" in module.RESERVED


# KUR-10 The extended Connection and Reading keep their old callers working.
def test_kur_10_old_callers_still_work():
    assert cost_source.Connection("cloud", "openai") == cost_source.Connection(
        origin="cloud", provider="openai"
    )
    reading = cost_source.Reading(Decimal(1), None, datetime.datetime.now())
    assert reading.lag_seconds is None
    assert cost_source.Connection().key is None


# KUR-23 Certificate and host name are checked: a bad one gives no reading, no key sent.
def test_kur_23_an_untrusted_certificate_is_refused(stub):
    cert, key = certificate(stub.certs, "other")  # valid for localhost, but not trusted
    other = new_state()
    server = serve(other, cert, key)
    try:
        found = cost_key_usage.fetch(
            connection(stub, base_url=other.url), timeout=3
        )
    finally:
        server.shutdown()
        server.server_close()
    assert found == (None, "unreachable") and other.seen == []


def test_kur_23_a_wrong_host_name_is_refused(stub, monkeypatch):
    cert, key = certificate(stub.certs, "wrong", names="DNS:other.test,IP:127.0.0.1")
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))  # trusted, but for another name
    other = new_state()
    server = serve(other, cert, key)
    try:
        found = cost_key_usage.fetch(connection(stub, base_url=other.url), timeout=3)
    finally:
        server.shutdown()
        server.server_close()
    assert found == (None, "unreachable") and other.seen == []


# KUR-24 The path alphabet, at setting time and at fetch time.
@pytest.mark.parametrize(
    "path", ["/k%2e%2e/x", "/k%40evil", "/a\\b", "/k\u00e9y", "/k\u2215y", "/\uff0fkey", "/k\n"]
)
def test_kur_24_the_path_alphabet_is_ascii_and_plain(stub, path):
    reading = {"path": path, "usage_field": "a"}
    assert cost_key_usage.setting_refusal(reading, True, "https://p.test", "openai")
    assert fetch(stub, reading=reading) == (None, "invalid_request")
    assert stub.seen == []
    code, _, _ = key_usage_http.fetch(
        {"host": "localhost", "port": stub.port, "path": path, "usage_field": "a", "key": KEY}
    )
    assert code == 2 and stub.seen == []


# KUR-25 Exactly one header carries the key, and nothing else is sent.
def test_kur_25_the_request_headers(stub):
    assert fetch(stub)[0] is not None
    (headers,) = stub.raw
    names = sorted(name.lower() for name, _ in headers)
    assert names == ["accept", "accept-encoding", "authorization", "host"]
    assert [v for _, v in headers if KEY in v] == ["Bearer " + KEY]
    assert dict(headers)["Accept"] == "application/json"
    assert stub.seen[0][0] == "/key"


# KUR-26 Proxy variables are ignored.
def test_kur_26_a_proxy_is_not_used(stub, monkeypatch):
    import socket

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    listener.settimeout(0.3)
    address = "http://127.0.0.1:%d" % listener.getsockname()[1]
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, address)
    monkeypatch.setenv("NO_PROXY", "")
    try:
        assert fetch(stub)[0] is not None
        with pytest.raises(OSError):  # nothing connected to the recording listener
            listener.accept()
    finally:
        listener.close()


# KUR-27 The total deadline cuts off a drip, and the worker is gone.
def test_kur_27_a_drip_is_cut_off_at_the_total_deadline(stub):
    import os
    import time

    stub.drip = True
    started = time.monotonic()
    found = cost_key_usage.fetch(connection(stub), timeout=1)
    assert found == (None, "timeout")
    assert time.monotonic() - started < 6
    with pytest.raises(OSError):
        os.kill(stub.process.pid, 0)  # reaped: no process is left


# KUR-28 The launcher is isolated; the server's environment does not reach the worker.
def test_kur_28_the_worker_runs_isolated(stub, tmp_path, monkeypatch):
    marker, log = tmp_path / "ran", tmp_path / "keylog"
    evil = tmp_path / "evil"
    evil.mkdir()
    (evil / "json.py").write_text("open(%r, 'w').write('x')\nraise SystemExit(9)\n" % str(marker))
    (evil / "sitecustomize.py").write_text("open(%r, 'w').write('x')\n" % str(marker))
    monkeypatch.setenv("PYTHONPATH", str(evil))
    monkeypatch.setenv("PYTHONSTARTUP", str(evil / "sitecustomize.py"))
    monkeypatch.setenv("PYTHONINSPECT", "1")
    monkeypatch.setenv("SSLKEYLOGFILE", str(log))
    assert fetch(stub)[0] is not None
    assert "-I" in stub.args[0] and "-B" in stub.args[0]
    assert not marker.exists() and not log.exists()
    env = stub.options["env"]
    assert "SSLKEYLOGFILE" not in env and not [n for n in env if n.startswith("PYTHON")]
    for blob in stub.environ:
        names = [item.split(b"=", 1)[0] for item in blob.split(b"\0") if item]
        assert names and not [n for n in names if n.startswith(b"PYTHON")]
        assert b"SSLKEYLOGFILE" not in names


def test_kur_28_the_worker_alone_writes_no_key_log(stub, tmp_path, monkeypatch):
    log = tmp_path / "keylog"
    environment = dict(os.environ, SSLKEYLOGFILE=str(log))
    config = {
        "host": "localhost",
        "port": stub.port,
        "path": "/key",
        "usage_field": "data.usage",
        "key": KEY,
    }
    worker = Path(key_usage_http.__file__)
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(worker)],
        input=json.dumps(config).encode(),
        capture_output=True,
        env=environment,
        timeout=20,
    )
    assert done.returncode == 0 and stub.seen and not log.exists()


# KUR-33 The TLS context: verified, host name checked, TLS 1.2 or later.
def test_kur_33_the_context_is_strict():
    context = key_usage_http.make_context()
    default = ssl.create_default_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
    assert context.verify_flags == default.verify_flags
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2


def test_kur_33_the_worker_uses_that_context(stub, monkeypatch):
    seen = []
    real = key_usage_http.make_context

    def spy():
        seen.append(real())
        return seen[-1]

    monkeypatch.setattr(key_usage_http, "make_context", spy)
    code, _, _ = key_usage_http.fetch(
        {"host": "localhost", "port": stub.port, "path": "/key", "usage_field": "data.usage", "key": KEY}
    )
    assert code == 0 and len(seen) == 1


# KUR-29 The worker checks the key itself.
@pytest.mark.parametrize("bad", ["short", "has space in it 123", "line\r\nX-A: b" + "c" * 12, "k" * 513, "caf\u00e9-key-123456", None, 5])
def test_kur_29_the_worker_refuses_a_bad_key(stub, bad):
    code, _, _ = key_usage_http.fetch(
        {"host": "localhost", "port": stub.port, "path": "/key", "usage_field": "data.usage", "key": bad}
    )
    assert code == 2 and stub.seen == []


# KUR-30 A worker that fails loudly is heard by nobody.
def test_kur_30_the_workers_stderr_is_discarded(stub, tmp_path, monkeypatch, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    script = tmp_path / "loud.py"
    script.write_text(
        "import sys\nsys.stderr.write('LOUD ' + sys.stdin.read())\nraise RuntimeError('LOUD')\n"
    )

    class Where:
        def __init__(self, *_):
            pass

        def with_name(self, _):
            return script

    monkeypatch.setattr(cost_key_usage, "Path", Where)
    found = cost_key_usage.fetch(connection(stub), timeout=3)
    out = capfd.readouterr()
    assert found[0] is None
    assert "LOUD" not in out.out + out.err + caplog.text and KEY not in out.out + out.err


# KUR-31 Port 0 is not port 443, and a missing port is.
@pytest.mark.parametrize("address", ["https://localhost:0/v1", "https://localhost:65536/v1", "https://localhost:x/v1"])
def test_kur_31_port_zero_is_refused(stub, address):
    assert fetch(stub, base_url=address) == (None, "invalid_request")
    assert cost_key_usage.setting_refusal(GOOD, True, address, "openai")
    assert stub.seen == []


def test_kur_31_a_missing_port_is_443():
    assert cost_key_usage.target("https://p.test/v1") == ("p.test", 443)
    assert cost_key_usage.target("https://p.test:8443/v1") == ("p.test", 8443)


# KUR-32 A zero is never "-0.0".
@pytest.mark.parametrize("raw", [b"-0.0", b"-0", b"0.0", b"-0e5"])
def test_kur_32_negative_zero_is_plain_zero(stub, raw):
    stub.body = b'{"data": {"usage": ' + raw + b', "limit": ' + raw + b"}}"
    found, _ = fetch(stub)
    assert found is not None
    for value in (found.usage_usd, found.limit_usd):
        assert not format(value, "f").startswith("-") and value == 0
