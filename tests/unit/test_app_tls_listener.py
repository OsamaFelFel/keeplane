"""The app's TLS listener for the gateway's calls, and the plain port's closing.

Cases ATS-01 to ATS-10 in app-tls-listener-cases.md. Certificates are made with
the openssl command for each test; loopback only.
"""

import json
import logging
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from common import certificates, credential_check
from config import app_tls
from integrations.gateway.agentgateway.runtime_config import overlay
from model_registry import runtime_urls

from tests.unit import test_gateway_bytes as bytes_pin
from tests.unit.test_certificate_checks import TlsServer, make_ca, make_leaf

pytestmark = pytest.mark.skipif(
    shutil.which("openssl") is None, reason="needs the openssl command to make certificates"
)

CONTROL_PLANE = Path(app_tls.__file__).resolve().parents[1]
RUNTIME = sorted(
    "/" + str(row.pattern)
    for row in runtime_urls.urlpatterns
    if str(row.pattern).startswith("internal/runtime/")
)
OTHER = ["/", "/health", "/health/app", "/health/ready", "/app/", "/api/status",
         "/api/runtime/session", "/internal/runtime", "/internal/"]  # fmt: skip
ON = {app_tls.ON: "1"}
CLOSED = {app_tls.CLOSE_PLAIN: "1"}


def reached(application, path):
    """Whether ``path`` reaches the wrapped application, or gets the 404."""
    seen, status = [], []

    def start_response(line, headers):
        status.append(line)

    def app(environ, start):
        seen.append(environ["PATH_INFO"])
        start("200 OK", [])
        return [b""]

    b"".join(application(app)({"PATH_INFO": path}, start_response))
    assert status == (["200 OK"] if seen else ["404 Not Found"])
    return bool(seen)


def plain(environ):
    return lambda app: app_tls.plain_application(app, environ)


def test_ats_01_the_installed_paths_are_those_the_generated_config_calls():
    targets = {model_id: "llm:model:" + model_id for model_id in bytes_pin.MODELS}
    generated = json.dumps(
        overlay(deepcopy(bytes_pin.BASE), bytes_pin.MODELS, targets, **bytes_pin.OPTIONS)
    )
    called = set(re.findall(r"/internal/runtime/[a-z/-]+", generated))
    # "invalid" is what the gateway asks for when it matches no model: not a route.
    assert called - {"/internal/runtime/installed/invalid"} == app_tls.INSTALLED_PATHS
    assert app_tls.INSTALLED_PATHS < set(RUNTIME)
    assert len(RUNTIME) == 8


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {app_tls.CLOSE_PLAIN: "0"},
        ON,
        {"GATEWAY_MODE": "managed"},
        {**CLOSED, "GATEWAY_MODE": "existing"},
        {**CLOSED, **ON, "GATEWAY_MODE": "existing"},
    ],
    ids=["unset", "off", "listener only", "managed", "customer-run closed", "customer-run both"],
)
def test_ats_02_the_plain_port_is_the_application_itself_unless_closed(environ):
    application = object()
    assert app_tls.plain_application(application, environ) is application


@pytest.mark.parametrize(
    "environ",
    [
        CLOSED,
        {**CLOSED, **ON},
        {**CLOSED, "GATEWAY_MODE": "managed"},
        {**CLOSED, "GATEWAY_MODE": "Existing"},
    ],
    ids=["closed without a listener", "closed with a listener", "managed named", "mistyped mode"],
)
def test_ats_03_a_closed_plain_port_answers_nothing_under_internal_runtime(environ):
    for path in [*RUNTIME, "/internal/runtime/", "/internal/runtime/anything"]:
        assert not reached(plain(environ), path), path
    for path in OTHER:
        assert reached(plain(environ), path), path


def test_ats_04_the_tls_port_answers_the_installed_paths_only():
    variants = [
        path
        for installed in app_tls.INSTALLED_PATHS
        for path in (installed + "/", installed.upper(), "/" + installed, installed + "/..")
    ]
    for path in [*RUNTIME, *OTHER, *variants, ""]:
        assert reached(app_tls.tls_application, path) == (path in app_tls.INSTALLED_PATHS), path


@pytest.mark.parametrize("name", [app_tls.ON, app_tls.CLOSE_PLAIN])
@pytest.mark.parametrize("value", ["true", "yes", " 1", "01", "on"])
def test_ats_05_a_setting_other_than_1_or_0_stops_the_start(name, value):
    with pytest.raises(SystemExit) as stop:
        app_tls.on_starting({name: value})
    assert str(stop.value) == f"Keeplane cannot start: {name} must be 1, 0 or unset"


def test_ats_05_an_asgi_server_refuses_both_settings():
    app_tls.refuse_asgi({})
    for environ in (ON, CLOSED):
        with pytest.raises(app_tls.SettingRefused):
            app_tls.refuse_asgi(environ)


@pytest.fixture
def pki(tmp_path):
    make_ca(tmp_path, "ca")
    cert, key = make_leaf(tmp_path, "ca", "app", days=90)
    return SimpleNamespace(dir=tmp_path, cert=cert, key=key)


def settings(pki, **changes):
    return {**ON, app_tls.CERTIFICATE: str(pki.cert), app_tls.KEY: str(pki.key), **changes}


def refusal(environ, now=None):
    with pytest.raises(app_tls.SettingRefused) as error:
        app_tls.check_certificate(environ, now)
    return str(error.value)


def test_ats_06_a_usable_pair_starts_without_a_warning(pki, caplog):
    app_tls.check_certificate(settings(pki))
    assert caplog.records == []


@pytest.mark.parametrize("name", [app_tls.CERTIFICATE, app_tls.KEY])
def test_ats_06_a_missing_setting_or_file_is_refused_by_name(pki, name):
    assert refusal(settings(pki, **{name: ""})) == f"{app_tls.ON} needs {name}"
    for path in (pki.dir / "absent", pki.dir):
        assert refusal(settings(pki, **{name: str(path)})) == (
            f"the file named by {name} cannot be read"
        )


@pytest.mark.parametrize("fault", ["another key", "not a key", "encrypted key", "not a certificate"])
def test_ats_06_a_pair_that_cannot_serve_is_refused(pki, fault):
    content = "not-a-pem-secret-text"
    changes = {}
    if fault == "another key":
        changes[app_tls.KEY] = str(make_leaf(pki.dir, "ca", "other")[1])
    elif fault == "encrypted key":
        locked = pki.dir / "locked.key"
        subprocess.run(
            ["openssl", "pkey", "-in", str(pki.key), "-aes256", "-passout", "pass:x",
             "-out", str(locked)],
            check=True, capture_output=True,
        )  # fmt: skip
        changes[app_tls.KEY] = str(locked)
    else:
        (pki.dir / "bad").write_text(content)
        name = app_tls.KEY if fault == "not a key" else app_tls.CERTIFICATE
        changes[name] = str(pki.dir / "bad")
    text = refusal(settings(pki, **changes))
    assert app_tls.CERTIFICATE in text and app_tls.KEY in text
    assert content not in text and "PRIVATE" not in text


def test_ats_07_an_expired_certificate_is_refused_and_a_close_expiry_warned(pki, caplog):
    end = certificates.describe(certificates.pem_certificates(pki.cert.read_bytes())[0])[
        "not_after"
    ]
    assert f"the certificate named by {app_tls.CERTIFICATE} expired on" in refusal(
        settings(pki), end + timedelta(seconds=1)
    )
    with caplog.at_level(logging.WARNING):
        app_tls.check_certificate(settings(pki), end - timedelta(days=30))
        app_tls.check_certificate(settings(pki), datetime(2000, 1, 1, tzinfo=timezone.utc))
    assert [record.getMessage().split(" expires on ")[0] for record in caplog.records] == [
        f"The certificate named by {app_tls.CERTIFICATE}",
        f"The certificate named by {app_tls.CERTIFICATE} is not valid yet",
    ]


def test_ats_07_check_credentials_reports_the_listener_certificate(pki, monkeypatch):
    soon = make_leaf(pki.dir, "ca", "soon", days=5)[0]
    monkeypatch.delenv("KEEPLANE_GATEWAY_CA_FILE", raising=False)
    monkeypatch.setattr(credential_check, "connection", SimpleNamespace(vendor="sqlite", settings_dict={}))
    monkeypatch.setenv(app_tls.CERTIFICATE, str(soon))
    assert credential_check.certificate_report([], 30) == ({}, [], [])
    monkeypatch.setenv(app_tls.ON, "1")
    report, refusals, warnings = credential_check.certificate_report([], 30)
    assert report["app_tls"]["certificates"][0]["status"] == "expires soon"
    assert refusals == [] and warnings[0].startswith("App TLS listener: certificate soon expires")


def test_ats_08_the_hook_replaces_the_process_only_with_the_listener_on(monkeypatch):
    started = []
    monkeypatch.setattr(app_tls.os, "execv", lambda *args: started.append(args))
    monkeypatch.setattr(app_tls.sys, "orig_argv", ["python", "/bin/gunicorn", "app:x"])
    app_tls.on_starting({})
    app_tls.on_starting({**ON, app_tls.SUPERVISED: "1"})
    app_tls.on_starting({**ON, **CLOSED, app_tls.SUPERVISED: "1"})
    assert started == []
    app_tls.on_starting(ON)
    assert started == [
        (sys.executable, [sys.executable, "-m", "config.app_tls", "/bin/gunicorn", "app:x"])
    ]


@pytest.mark.parametrize(
    "environ",
    [
        CLOSED,
        {**CLOSED, "GATEWAY_MODE": "existing"},
        {**CLOSED, **ON, "GATEWAY_MODE": "existing"},
        {**ON, "GATEWAY_MODE": "existing"},
    ],
    ids=["closed without a listener", "customer-run closed", "customer-run both",
         "customer-run listener"],
)
def test_ats_13_settings_that_contradict_each_other_stop_the_start(monkeypatch, environ):
    monkeypatch.setattr(app_tls.os, "execv", lambda *args: pytest.fail("started"))
    with pytest.raises(SystemExit, match="Keeplane cannot start: KEEPLANE_APP_TLS"):
        app_tls.on_starting(environ)


def test_ats_08_the_two_servers_differ_only_in_what_makes_one_the_tls_one(pki):
    environ = settings(pki, GUNICORN_CMD_ARGS="--workers 2")
    (first, shared), (second, tls) = app_tls.commands(["/bin/gunicorn", "app:x"], environ)
    assert first == [sys.executable, "/bin/gunicorn", "app:x"]
    assert shared == {**environ, app_tls.SUPERVISED: "1"}
    assert second == [
        sys.executable, "-m", "gunicorn",
        "--config", str(CONTROL_PLANE / "config" / "gunicorn.conf.py"),
        "--bind", "0.0.0.0:3443",
        "--certfile", str(pki.cert), "--keyfile", str(pki.key),
        "--no-control-socket", "config.tls_wsgi:application",
    ]  # fmt: skip
    assert tls == {name: value for name, value in shared.items() if name != "GUNICORN_CMD_ARGS"}


SUPERVISE = """
import json, sys
from config.app_tls import supervise
servers = [([sys.executable, "-c", code], None) for code in json.loads(sys.argv[1])]
sys.exit(supervise(servers, grace=float(sys.argv[2])))
"""
# Each stand-in writes its process id, then does what the case needs.
SERVE = "import os, signal, subprocess, sys, time; "
READY = "open({!r}, 'w').write(str(os.getpid())); "
STAY = "time.sleep(60)"


def supervised(tmp_path, *bodies, grace=10):
    """Run the supervisor over stand-in servers; (process, their pid files)."""
    files = [tmp_path / f"pid-{number}" for number in range(len(bodies))]
    codes = [
        SERVE + body.replace("READY; ", READY.format(str(path)))
        for path, body in zip(files, bodies)
    ]
    process = subprocess.Popen(
        [sys.executable, "-c", SUPERVISE, json.dumps(codes), str(grace)], cwd=CONTROL_PLANE
    )
    for _ in range(200):
        if all(path.exists() and path.read_text() for path in files):
            break
        time.sleep(0.05)
    return process, files


def alive(path):
    try:
        state = Path(f"/proc/{path.read_text()}/stat").read_text().rsplit(") ", 1)[1][0]
    except OSError:
        return False
    return state != "Z"


@pytest.mark.parametrize("first", [True, False], ids=["plain", "TLS"])
@pytest.mark.parametrize("code", [0, 3])
def test_ats_09_either_server_stopping_stops_the_other(tmp_path, first, code):
    bodies = [f"READY; time.sleep(1); sys.exit({code})", "READY; " + STAY]
    process, files = supervised(tmp_path, *(bodies if first else bodies[::-1]))
    assert process.wait(timeout=20) == (code or 1)
    assert not any(alive(path) for path in files)


def test_ats_09_a_killed_server_stops_the_other(tmp_path):
    process, files = supervised(tmp_path, "READY; " + STAY, "READY; " + STAY)
    os.kill(int(files[1].read_text()), signal.SIGKILL)
    assert process.wait(timeout=20) == 1
    assert not alive(files[0])


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_ats_09_a_requested_stop_is_passed_on_and_is_a_clean_end(tmp_path, number):
    body = (
        "signal.signal({0}, lambda *a: (open({1!r}, 'w').write('stopped'), sys.exit(0))); "
        "READY; time.sleep(60)"
    )
    marks = [tmp_path / "mark-0", tmp_path / "mark-1"]
    process, _files = supervised(tmp_path, *(body.format(int(number), str(mark)) for mark in marks))
    process.send_signal(number)
    assert process.wait(timeout=20) == 0
    assert [mark.read_text() for mark in marks] == ["stopped", "stopped"]


def test_ats_09_a_server_that_will_not_stop_and_what_it_left_are_killed(tmp_path):
    left = tmp_path / "left"
    stubborn = (
        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(left)!r}, 'w').write(str(child.pid)); READY; " + STAY
    )
    process, files = supervised(tmp_path, stubborn, "READY; " + STAY, grace=1)
    for _ in range(200):
        if left.exists() and left.read_text():
            break
        time.sleep(0.05)
    os.kill(int(files[1].read_text()), signal.SIGKILL)
    assert process.wait(timeout=20) == 1
    # A killed process takes a moment to go.
    for _ in range(100):
        if not alive(files[0]) and not alive(left):
            break
        time.sleep(0.05)
    assert not alive(files[0]) and not alive(left)


def test_ats_09_a_refused_start_runs_no_server(pki, monkeypatch, caplog):
    for name, value in settings(pki, **{app_tls.KEY: ""}).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(app_tls, "supervise", lambda servers: pytest.fail("a server was started"))
    assert app_tls.main(["/bin/gunicorn"]) == 1
    assert f"Keeplane cannot start: {app_tls.ON} needs {app_tls.KEY}" in caplog.text


@pytest.mark.parametrize("certfile", [None, "/app.crt"], ids=["plain", "TLS"])
def test_ats_10_only_the_tls_worker_waits_for_the_detector(monkeypatch, certfile):
    from personal_data import inspection

    loading, notified = [True, True, False], []
    monkeypatch.delenv("FIRST_ADMIN_PASSWORD_FILE", raising=False)
    monkeypatch.setattr(inspection, "warm_up", lambda: True)
    monkeypatch.setattr(inspection, "detection_starting", lambda: loading.pop(0))
    hook = runpy.run_path(str(CONTROL_PLANE / "config" / "gunicorn.conf.py"))["post_worker_init"]
    worker = SimpleNamespace(
        cfg=SimpleNamespace(certfile=certfile), notify=lambda: notified.append(True)
    )
    hook(worker)
    assert (len(notified), len(loading)) == ((2, 0) if certfile else (0, 3))


def test_ats_10_the_listener_answers_only_with_the_expected_404(pki):
    server = TlsServer(pki.cert, pki.key)
    # The stand-in answers every GET with 200, so it is not the TLS server.
    assert certificates.listener_answers(server.port, timeout=2) is False
    server.listener.close()
    assert certificates.listener_answers(server.port, timeout=0.5) is False


def test_ats_10_readiness_asks_loopback_and_takes_the_404_for_an_answer(pki, monkeypatch):
    asked, connect = [], certificates.socket.create_connection
    server = TlsServer(pki.cert, pki.key)

    def loopback(address, timeout):
        asked.append(address)
        return connect(("127.0.0.1", server.port), timeout=timeout)

    monkeypatch.setattr(certificates.socket, "create_connection", loopback)
    monkeypatch.setattr(certificates.ssl.SSLSocket, "recv", lambda *args: b"HTTP/1.1 404")
    assert certificates.listener_answers(3443, timeout=2) is True
    assert asked == [("127.0.0.1", 3443)]
