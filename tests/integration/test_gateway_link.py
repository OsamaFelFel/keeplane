"""The admin's view of the link from the gateway to the app.

Cases GL-01 to GL-25 in gateway-link-cases.md. Certificates are made with
openssl in a temporary folder, the listener is a TLS server on loopback and the
gateway copies are the in-memory one.
"""

import importlib.util
import json
import logging
import re
import runpy
import socket
import socketserver
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from wsgiref.simple_server import WSGIRequestHandler, make_server

import pytest
from common.certificates import plain_runtime_answer
from config import app_tls
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.wsgi import get_wsgi_application
from django.test import Client
from integrations.gateway.agentgateway import applied, runtime_readback
from integrations.gateway.agentgateway.runtime_config import APP_TLS_PORT
from integrations.gateway.interface import AppTls
from model_registry import gateway_link, use_cases, views
from model_registry.management.commands import (
    check_plain_port_closing as closing_command,
)

from tests.support.memory_gateway import MemoryGateway

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "gl_app_link", REPO / "deploy/local/app_link.py"
)
app_link = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app_link)


class Listener(socketserver.ThreadingTCPServer):
    """A TLS server that answers 404, as the app's TLS listener does to GET /."""

    daemon_threads = True

    def __init__(self, certificate, key):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                try:
                    with context.wrap_socket(self.request, server_side=True) as tls:
                        if tls.recv(1024):
                            tls.sendall(b"HTTP/1.1 404 Not Found\r\n\r\n")
                except (OSError, ssl.SSLError):
                    pass

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.serve_forever, args=(0.02,), daemon=True
        ).start()


class PlainPort(socketserver.ThreadingTCPServer):
    """The app's plain port: it answers the status it is told to."""

    daemon_threads = True

    def __init__(self):
        self.status, server = b"405 Method Not Allowed", self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                if self.request.recv(1024):
                    self.request.sendall(b"HTTP/1.1 " + server.status + b"\r\n\r\n")

        super().__init__(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.serve_forever, args=(0.02,), daemon=True
        ).start()


@pytest.fixture(autouse=True)
def plain(monkeypatch):
    server = PlainPort()
    monkeypatch.setattr(gateway_link, "PLAIN_PORT", server.server_address[1])
    yield server
    server.shutdown()
    server.server_close()


class Link:
    def __init__(self, runtime, monkeypatch, *, days=365, ca_days=3650, name="app"):
        app_link.make_folders(runtime)
        app_link.make_ca(runtime, days=ca_days)
        app_link.make_server(runtime, days=days, name=name)
        self.base = app_link.folder(runtime)
        self.server = Listener(
            self.base / "server/tls.crt", self.base / "server/tls.key"
        )
        monkeypatch.setattr(
            gateway_link,
            "configured_gateway",
            lambda environ: SimpleNamespace(
                app_tls_port=lambda: self.server.server_address[1]
            ),
        )
        self.gateway = MemoryGateway()
        self.gateway.records = {"m": {"id": "m", "value": {"name": "m"}}}
        self.gateway.app_calls = [("app", self.ca())]
        self.environ = {
            "GATEWAY_MODE": "managed",
            "KEEPLANE_APP_TLS": "1",
            "KEEPLANE_APP_TLS_CERT_FILE": str(self.base / "server/tls.crt"),
            "KEEPLANE_APP_TLS_CA_FILE": str(self.base / "ca/ca.pem"),
        }

    def ca(self):
        return (self.base / "ca/ca.pem").read_text()

    def report(self, *, later=0, copies=None):
        now = datetime.now(timezone.utc) + timedelta(days=later)
        install = SimpleNamespace(targets=copies or [(None, self.gateway)])
        return gateway_link.report(self.environ, install, now=now)


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def build(**options):
        link = Link(tmp_path / str(len(made)), monkeypatch, **options)
        made.append(link)
        return link

    yield build
    for link in made:
        link.server.shutdown()
        link.server.server_close()


def told(report):
    return report["state"], report["encrypted"], report["problems"]


def test_gl_01_an_encrypted_link_shows_both_dates_and_the_open_port(make):
    link = make()

    report = link.report()

    assert told(report) == ("ok", True, [])
    assert report["plain_port"] == "open" and report["off_reason"] is None
    assert report["copies"] == [{"name": "The gateway", "calls": "tls"}]
    assert set(report["app_certificate"]) == {"expires", "days_left", "status"}
    assert report["app_certificate"]["days_left"] in (364, 365)
    assert report["authority"]["days_left"] in (3649, 3650)
    text = json.dumps(report)
    assert str(link.base) not in text and "BEGIN" not in text and "sha256" not in text
    # The answer says when it was read.
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", report["read_at"])


@pytest.mark.parametrize(
    "later, expected",
    [(334, "ok"), (336, "warning"), (366, "error")],
)


def test_gl_02_a_certificate_warns_from_30_days_and_is_an_error_after(
    make, later, expected
):
    report = make().report(later=later)

    assert report["state"] == expected
    assert report["problems"] == (
        ["app_certificate_expired"] if expected == "error" else []
    )


def test_gl_03_an_authority_warns_and_then_shows_as_expired(make):
    link = make(days=20, ca_days=20)
    assert link.report()["state"] == "warning"
    # Also while no copy shows how it calls.
    link.gateway.enrolled = False
    assert link.report()["state"] == "warning"
    link.gateway.enrolled = True

    report = link.report(later=21)

    assert report["authority"]["status"] == "expired"
    assert "authority_expired" in report["problems"]


def test_gl_04_a_name_the_certificate_does_not_carry_is_an_error(make):
    link = make(name="other")

    assert told(link.report()) == ("error", True, ["wrong_name"])


def test_gl_05_a_gateway_that_trusts_another_authority_is_an_error(make):
    other, link = make(), make()
    link.gateway.app_calls = [("app", other.ca())]

    assert told(link.report()) == ("error", True, ["other_authority"])


def test_gl_06_a_listener_that_does_not_answer_is_an_error(make):
    link = make()
    link.server.shutdown()
    link.server.server_close()

    report = link.report()

    assert told(report) == ("error", True, ["listener_not_answering"])
    # The date still comes from the certificate's file.
    assert report["app_certificate"]["status"] == "valid"


@pytest.mark.parametrize(
    "calls, way",
    [
        ([(None, None)], "plain"),
        ([(None, None), ("app", "CA")], "mixed"),
    ],
)
def test_gl_07_a_copy_that_calls_over_plain_http_is_not_encrypted(make, calls, way):
    link = make()
    moved = MemoryGateway()
    moved.records, moved.app_calls = link.gateway.records, [("app", link.ca())]
    link.gateway.app_calls = [
        (name, link.ca() if ca else None) for name, ca in calls
    ]

    report = link.report(copies=[("gateway-0", moved), ("gateway-1", link.gateway)])

    assert told(report) == ("off", False, [])
    assert report["off_reason"] == "gateway_not_moved"
    assert [copy["calls"] for copy in report["copies"]] == ["tls", way]


@pytest.mark.parametrize("fault, way", [("unreadable", "unknown"), ("empty", "none")])
def test_gl_08_a_copy_that_shows_no_call_is_not_claimed_as_encrypted(
    make, fault, way
):
    link = make()
    if fault == "unreadable":
        link.gateway.readable = False
    else:
        link.gateway.enrolled = False

    report = link.report()

    assert told(report) == ("unknown", None, [])
    assert report["copies"][0]["calls"] == way


@pytest.mark.parametrize(
    "written, reason",
    [
        ("certificates", "certificates"),
        ("no_answer", "no_answer"),
        ("", "not_set_up"),
        ("/a/path or any text", "not_set_up"),
    ],
)
def test_gl_09_a_link_left_off_says_why_in_known_words_only(written, reason):
    report = gateway_link.report(
        {"KEEPLANE_APP_TLS": "0", "KEEPLANE_APP_TLS_OFF": written}, None
    )

    assert told(report) == ("off", False, [])
    assert report["off_reason"] == reason and report["plain_port"] == "open"


def test_gl_09b_a_closed_plain_port_and_a_gateway_you_run(plain, monkeypatch):
    plain.status = b"404 Not Found"
    closed = gateway_link.report({"KEEPLANE_APP_TLS_CLOSE_PLAIN": "1"}, None)
    assert closed["plain_port"] == "closed"
    # Where it does not apply, nothing is asked.
    monkeypatch.setattr(gateway_link, "plain_runtime_answer", None)
    assert gateway_link.report({"GATEWAY_MODE": "existing"}, None) == {
        "applies": False
    }


@pytest.mark.parametrize("key", ["extAuthz", "oauthTokenExchange"])
@pytest.mark.parametrize("tls", [False, True])
def test_gl_10_the_applied_config_shows_how_each_call_reaches_the_app(
    tmp_path, tls, key
):
    ca = tmp_path / "ca.pem"
    app_link.make_folders(tmp_path)
    app_link.make_ca(tmp_path)
    ca.write_bytes((app_link.folder(tmp_path) / "ca/ca.pem").read_bytes())
    app_tls = AppTls("app", "app", str(ca)) if tls else None
    call = {
        "host": f"app:{APP_TLS_PORT}" if tls else "app:3000",
        "policies": {"backendAuth": {"key": {"value": {"file": "/k"}}}},
        "protocol": {"http": {}},
    }
    if tls:
        call["policies"]["backendTLS"] = {"root": str(ca), "hostname": "app"}
    loaded = {"routes": [{key: runtime_readback.compiled_callback(call, app_tls)}]}

    expected = ("app", ca.read_text()) if tls else (None, None)
    assert applied.app_calls(loaded) == {expected}


@pytest.mark.parametrize("who, status", [("admin", 200), ("developer", 403), ("", 401)])
def test_gl_11_only_an_admin_reads_the_view(
    domain_services, monkeypatch, who, status
):
    identity = domain_services.identity
    monkeypatch.setattr("common.api.IDENTITY", identity)
    admin = identity.login("first-admin", "first-test-password-123")
    identity.create_user(
        {
            "username": "dev-one",
            "password": "developer-password-123",
            "role": "developer",
        },
        identity.authenticated_user(admin).pk,
    )
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.delenv("KEEPLANE_APP_TLS", raising=False)
    monkeypatch.setattr(views, "copies_install", lambda: None)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY", MemoryGateway())
    gateway_link._cache.clear()
    client = Client()
    if who == "admin":
        client.cookies["keeplane_session"] = admin
    elif who:
        client.cookies["keeplane_session"] = identity.login(
            "dev-one", "developer-password-123"
        )

    answered = client.get("/api/gateway-link")

    assert answered.status_code == status
    assert ("plain_port" in answered.json()) == (who == "admin")


def test_gl_12_the_apps_log_warns_once_a_day(make, caplog):
    link = make(days=10, ca_days=10)
    waits = []

    class Stop(Exception):
        pass

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise Stop

    with caplog.at_level(logging.WARNING, "keeplane.app_tls"), pytest.raises(Stop):
        gateway_link.log_expiry_daily(link.environ, sleep=sleep)

    assert waits == [86400, 86400]
    lines = [record.getMessage() for record in caplog.records]
    assert len(lines) == 4
    assert all("expires on" in line and str(link.base) not in line for line in lines)
    assert gateway_link.expiry_warnings(make().environ) == []


@pytest.mark.parametrize("fault", ["down", "name"])
def test_gl_13_the_listener_is_asked_even_when_no_copy_shows_a_call(make, fault):
    link = make()
    link.gateway.enrolled = False
    if fault == "down":
        link.server.shutdown()
        link.server.server_close()
        expected = "listener_not_answering"
    else:
        # The CA file holds another CA than the one that signed the pair.
        link.environ["KEEPLANE_APP_TLS_CA_FILE"] = str(make().base / "ca/ca.pem")
        gateway_link.configured_gateway = lambda environ: SimpleNamespace(
            app_tls_port=lambda: link.server.server_address[1]
        )
        expected = "other_authority"

    assert told(link.report()) == ("error", None, [expected])


def test_gl_14_two_reads_in_half_a_minute_ask_once(make, monkeypatch):
    link, asked, now = make(), [], [1000.0]
    real = gateway_link.listener_presents
    monkeypatch.setattr(
        gateway_link,
        "listener_presents",
        lambda *args: asked.append(1) or real(*args),
    )
    install = SimpleNamespace(targets=[(None, link.gateway)])
    gateway_link._cache.clear()

    for later in (0, 29, 31):
        now[0] = 1000.0 + later
        gateway_link.cached_report(link.environ, install, clock=lambda: now[0])

    assert len(asked) == 2
    gateway_link._cache.clear()


def test_gl_15_a_listener_that_never_answers_is_given_up_on(make, monkeypatch):
    link = make()
    silent = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setattr(
        gateway_link,
        "configured_gateway",
        lambda environ: SimpleNamespace(app_tls_port=lambda: silent.getsockname()[1]),
    )
    monkeypatch.setattr(gateway_link, "PROBE_SECONDS", 0.3)
    began = time.monotonic()

    with silent:
        report = link.report()

    assert report["problems"] == ["listener_not_answering"]
    assert time.monotonic() - began < 3


@pytest.mark.parametrize("certfile, started", [(None, 1), ("/tls.crt", 0)])
def test_gl_16_only_the_plain_server_logs_the_daily_warning(
    monkeypatch, certfile, started
):
    called = threading.Event()
    monkeypatch.setattr(gateway_link, "log_expiry_daily", lambda _: called.set())
    monkeypatch.setattr("personal_data.inspection.warm_up", lambda: None)
    monkeypatch.setattr("personal_data.inspection.detection_starting", lambda: False)
    monkeypatch.setenv("KEEPLANE_APP_TLS", "1")
    monkeypatch.delenv("FIRST_ADMIN_PASSWORD_FILE", raising=False)
    path = REPO / "components/control-plane/config/gunicorn.conf.py"
    server = runpy.run_path(str(path))

    server["post_worker_init"](SimpleNamespace(cfg=SimpleNamespace(certfile=certfile)))

    assert called.wait(2 if started else 0.2) is bool(started)


def test_gl_17_one_tls_copy_beside_an_unreadable_one_is_not_known(make):
    link = make()
    other = MemoryGateway()
    other.readable = False

    report = link.report(copies=[("gateway-0", link.gateway), ("gateway-1", other)])

    assert told(report) == ("unknown", None, [])
    assert [copy["calls"] for copy in report["copies"]] == ["tls", "unknown"]


def test_gl_18_a_certificate_that_has_expired_is_an_error_today(make):
    link = make(days=-1)

    report = link.report()

    assert told(report) == ("error", True, ["app_certificate_expired"])
    assert report["app_certificate"]["days_left"] < 0


@pytest.mark.parametrize("name", ["a\x00b", "a" * 300])
def test_gl_19_a_name_no_certificate_can_carry_is_an_error(make, name):
    link = make()
    link.gateway.app_calls = [(name, link.ca())]

    assert told(link.report()) == ("error", True, ["wrong_name"])


@pytest.mark.parametrize("protected", [True, False])
def test_gl_20_a_gateway_left_on_tls_with_no_listener_is_an_error(make, protected):
    link = make()
    link.environ["KEEPLANE_APP_TLS"] = "0"

    if protected:
        report = link.report()
    else:
        report = gateway_link.report(link.environ, None, link.gateway)

    assert told(report) == ("error", False, ["listener_off"])
    assert report["off_reason"] == "app_not_listening"
    assert report["copies"] == [{"name": "The gateway", "calls": "tls"}]


def test_gl_21_a_fresh_read_is_new_and_nobody_waits_for_one_running(
    make, monkeypatch
):
    link = make()
    install = SimpleNamespace(targets=[(None, link.gateway)])
    gateway_link._cache.clear()
    asked, hold, inside = [], threading.Event(), threading.Event()

    def read(environ, install, gateway=None):
        asked.append(1)
        if len(asked) != 2:
            inside.set()
            hold.wait(5)
        return {"applies": True, "read": len(asked)}

    monkeypatch.setattr(gateway_link, "report", read)
    ask = lambda **options: gateway_link.cached_report(
        link.environ, install, **options
    )
    answers = []
    first = threading.Thread(target=lambda: answers.append(ask()))
    first.start()
    assert inside.wait(5)
    # Nothing has been read yet: said at once, without waiting.
    assert ask(fresh=True) == gateway_link.READING and len(asked) == 1
    hold.set()
    first.join(5)
    assert answers == [{"applies": True, "read": 1}]

    assert ask() == {"applies": True, "read": 1}
    assert ask(fresh=True) == {"applies": True, "read": 2}

    hold.clear()
    inside.clear()
    third = threading.Thread(target=lambda: ask(fresh=True))
    third.start()
    assert inside.wait(5)
    # A second reader gets the last answer while that one runs.
    assert ask(fresh=True) == {"applies": True, "read": 2} and len(asked) == 3
    hold.set()
    third.join(5)
    gateway_link._cache.clear()


@pytest.mark.parametrize("query, fresh", [("", False), ("?fresh=1", True)])
def test_gl_21_only_the_button_asks_for_a_fresh_read(
    domain_services, monkeypatch, query, fresh
):
    identity = domain_services.identity
    monkeypatch.setattr("common.api.IDENTITY", identity)
    seen = []
    monkeypatch.setattr(views, "copies_install", lambda: None)
    monkeypatch.setattr(
        views,
        "cached_link_report",
        lambda *args, **options: seen.append(options) or {"applies": True},
    )
    client = Client()
    client.cookies["keeplane_session"] = identity.login(
        "first-admin", "first-test-password-123"
    )

    assert client.get("/api/gateway-link" + query).status_code == 200
    assert seen == [{"fresh": fresh}]


def test_gl_22_the_port_is_shown_as_it_answers_not_as_set(make, plain):
    link = make()
    link.environ["KEEPLANE_APP_TLS_CLOSE_PLAIN"] = "1"
    assert link.report()["plain_port"] == "open"

    link.environ["KEEPLANE_APP_TLS_CLOSE_PLAIN"] = "0"
    plain.status = b"404 Not Found"
    assert link.report()["plain_port"] == "closed"

    plain.shutdown()
    plain.server_close()
    assert link.report()["plain_port"] == "unknown"


@pytest.mark.parametrize("closed, shown", [("0", "open"), ("1", "closed")])
def test_gl_23_the_ask_reads_the_real_application(closed, shown, monkeypatch):
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    application = app_tls.plain_application(
        get_wsgi_application(), {app_tls.CLOSE_PLAIN: closed}
    )

    class Quiet(WSGIRequestHandler):
        def log_message(self, *args):
            pass

    with make_server("127.0.0.1", 0, application, handler_class=Quiet) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            assert plain_runtime_answer(server.server_port, 5) == shown
        finally:
            server.shutdown()


@pytest.mark.parametrize("fault", [None, "plain", "unreadable", "empty"])
@pytest.mark.parametrize("reason", ["", "certificates", "no_answer"])
def test_gl_24_a_plain_install_is_never_told_the_app_left_tls(fault, reason):
    environ = {"KEEPLANE_APP_TLS": "0", "KEEPLANE_APP_TLS_OFF": reason}
    copies = []
    for name in ("gateway-0", "gateway-1"):
        gateway = one_model()
        gateway.app_calls = [(None, None)]
        gateway.readable = fault != "unreadable"
        gateway.enrolled = fault != "empty"
        if fault is None:
            gateway.app_calls = []
        copies.append((name, gateway))

    report = gateway_link.report(environ, SimpleNamespace(targets=copies))

    assert told(report) == ("off", False, [])
    assert report["off_reason"] == (reason or "not_set_up")


def one_model():
    gateway = MemoryGateway()
    gateway.records = {"m": {"id": "m", "value": {"name": "m"}}}
    return gateway


def copies_that(*kinds):
    found = []
    for index, kind in enumerate(kinds):
        gateway = one_model()
        gateway.app_calls = {
            "tls": [("app", "CA")],
            "plain": [(None, None)],
            "mixed": [(None, None), ("app", "CA")],
        }.get(kind, [])
        gateway.readable = kind != "unknown"
        found.append((f"gateway-{index}", gateway))
    return found


@pytest.mark.parametrize(
    "kinds, held",
    [
        (("tls",), None),
        (("tls", "tls", "tls"), None),
        ((), "No gateway copy was found."),
        (("tls", "plain"), "gateway-1 still calls Keeplane over plain HTTP."),
        (("mixed", "tls"), "gateway-0 still sends some calls"),
        (("tls", "unknown"), "gateway-1 could not be read."),
        (("tls", "none"), "gateway-1 has loaded no check"),
    ],
)
def test_gl_25_the_port_may_be_closed_only_when_every_copy_has_moved(
    monkeypatch, kinds, held
):
    targets = copies_that(*kinds)
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.setattr(
        closing_command,
        "copies_install",
        lambda: SimpleNamespace(targets=targets) if targets else None,
    )
    monkeypatch.setattr(closing_command, "MODEL_GATEWAY", None)

    if held is None:
        call_command("check_plain_port_closing")
    else:
        with pytest.raises(CommandError, match=held):
            call_command("check_plain_port_closing")


def test_gl_25_a_gateway_you_run_keeps_its_plain_port(monkeypatch):
    monkeypatch.setenv("GATEWAY_MODE", "existing")
    with pytest.raises(CommandError, match="stays open"):
        call_command("check_plain_port_closing")
