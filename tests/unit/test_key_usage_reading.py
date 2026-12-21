"""The key's own usage reading: the setting's checks, the worker and the source.

Cases KUR-01 to KUR-12 in key-usage-reading-cases.md. Every request goes to a local
HTTPS stub; nothing reaches a real provider. The stub's certificate is trusted only by
the worker's own process, through SSL_CERT_FILE.
"""

import datetime
import json
import logging
import ssl
import subprocess
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from common import cost_source
from model_registry import cost_key_usage, key_usage_http
from model_registry.resolved_keys import ResolvedProviderKey

from tests.support import cost_source_kit as kit

KEY = "sk-sentinel-0123456789abcdef"
GOOD = {"path": "/key", "usage_field": "data.usage", "limit_field": "data.limit"}
ANSWER = {"data": {"usage": 1.25, "limit": 10}}


def certificate(folder):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    import ipaddress

    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    built = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(private, hashes.SHA256())
    )
    cert, key = folder / "cert.pem", folder / "key.pem"
    cert.write_bytes(built.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert, key


class Stub(ThreadingHTTPServer):
    daemon_threads = True


@pytest.fixture
def stub(tmp_path, monkeypatch):
    cert, key = certificate(tmp_path)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    state = SimpleNamespace(
        seen=[],
        status=200,
        type="application/json",
        body=json.dumps(ANSWER).encode(),
        headers={},
        delay=0,
        workers=[],
        argv=[],
        environ=[],
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.seen.append((self.path, dict(self.headers)))
            for pid in list(state.workers):
                for name, found in (("cmdline", state.argv), ("environ", state.environ)):
                    try:
                        found.append(Path("/proc/%d/%s" % (pid, name)).read_bytes())
                    except OSError:
                        pass
            if state.delay:
                threading.Event().wait(state.delay)
            try:
                self.send_response(state.status)
                self.send_header("Content-Type", state.type)
                self.send_header("Content-Length", str(len(state.body)))
                for name, value in state.headers.items():
                    self.send_header(name, value.replace("{port}", str(port)))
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
    port = server.server_address[1]
    state.url = "https://localhost:%d/v1" % port
    state.port = port
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    real = subprocess.Popen

    def watched(*args, **options):
        process = real(*args, **options)
        state.workers.append(process.pid)
        state.args = args
        return process

    monkeypatch.setattr(subprocess, "Popen", watched)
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
