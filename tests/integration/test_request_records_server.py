"""The receiver behind a real Gunicorn TLS server, one worker and eight threads.

Case RR-13 in tests/unit/request-records-cases.md. The gate is held open (RR-06
covers it); certificates and credentials are made up here.
"""

import http.client
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from request_records import receiver

from tests.support.record_posts import attributes, post
from tests.unit.test_certificate_checks import make_ca, make_leaf

REPO = Path(__file__).resolve().parents[2]
SERVER = REPO / "components" / "control-plane"
RIG = '''"""The TLS server's application with the records gate held open."""

import os

from django.core.wsgi import get_wsgi_application

from config.app_tls import tls_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django_application = get_wsgi_application()

from request_records.tls import Records, records_application


class Open:
    def open(self):
        return True


records = Records(os.environ, gate=Open())
application = records_application(
    tls_application(django_application), os.environ, records
)
'''


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("records-server")
    make_ca(folder, "ca")
    cert, key = make_leaf(folder, "ca", "app", days=2)
    record_key, callback_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    for name, text in (("record-key", record_key), ("callback-key", callback_key),
                       ("secret", secrets.token_urlsafe(48))):
        (folder / name).write_text(text + "\n")
        (folder / name).chmod(0o600)
    (folder / "records_rig.py").write_text(RIG)
    port = free_port()
    environ = {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": os.pathsep.join([str(folder), str(SERVER)]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "DJANGO_SECRET_KEY_FILE": str(folder / "secret"),
        "KEEPLANE_SQLITE_PATH": str(folder / "keeplane.sqlite3"),
        "RUNTIME_AUTHORIZER_KEY_FILE": str(folder / "callback-key"),
        "KEEPLANE_REQUEST_RECORDS": "1",
        "KEEPLANE_REQUEST_RECORDS_CREDENTIAL_FILE": str(folder / "record-key"),
    }
    subprocess.run(
        [sys.executable, str(SERVER / "manage.py"), "migrate", "--verbosity", "0"],
        env=environ, cwd=SERVER, check=True, timeout=120,
    )
    log = (folder / "server.log").open("w")
    process = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", "--config", str(SERVER / "config/gunicorn.conf.py"),
         "--bind", f"127.0.0.1:{port}", "--certfile", str(cert), "--keyfile", str(key),
         "--no-control-socket", "records_rig:application"],
        env=environ, cwd=SERVER, stdout=log, stderr=subprocess.STDOUT,
    )
    context = ssl.create_default_context(cafile=str(folder / "ca.crt"))
    context.check_hostname = False

    class Server:
        credential = record_key
        output = folder / "server.log"

        def connect(self, timeout=30):
            return http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=timeout)

        def raw(self):
            return context.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=30))

    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                connection = Server().connect(timeout=2)
                connection.request("GET", "/")
                connection.getresponse().read()
                break
            except OSError:
                assert time.monotonic() < deadline, (folder / "server.log").read_text()
                time.sleep(0.2)
        yield Server()
    finally:
        process.terminate()
        process.wait(30)
        log.close()


def headers(server, **changes):
    return {"Content-Type": "application/x-protobuf",
            "X-Keeplane-Record-Credential": server.credential, **changes}


def send(connection, server, body, **changes):
    connection.request("POST", receiver.PATH, body, headers(server, **changes))
    answer = connection.getresponse()
    return answer.status, answer.read(), answer


def head(server, length, credential=None):
    return (f"POST {receiver.PATH} HTTP/1.1\r\nHost: app\r\n"
            "Content-Type: application/x-protobuf\r\n"
            f"X-Keeplane-Record-Credential: {credential or server.credential}\r\n"
            f"Content-Length: {length}\r\n\r\n").encode()


def ended(connection):
    """Read until the server ends the connection; what it answered, if anything."""
    try:
        data = connection.recv(4096)
    except TimeoutError:
        raise
    except OSError:
        return b""
    return data


def test_rr_13_posts_are_read_over_tls_on_one_connection(server):
    connection = server.connect()
    body = post(*[attributes()] * 512)
    for _ in range(3):
        status, content, answer = send(connection, server, body)
        assert (status, content) == (200, b"")
        assert answer.getheader("Content-Type") == "application/x-protobuf"


def test_rr_13_a_refusal_with_an_unread_body_leaves_no_connection_out_of_step(server):
    connection = server.connect()
    for _ in range(3):
        try:
            status, content, _ = send(
                connection, server, b"GET / HTTP/1.1\r\n\r\n" * 10,
                **{"X-Keeplane-Record-Credential": "x" * 43},
            )
        except OSError:
            connection.close()
            continue
        assert (status, content) == (403, b"")
    assert send(server.connect(), server, post(attributes()))[0] == 200


@pytest.mark.parametrize("trickle", [False, True], ids=["stalled", "trickled"])
def test_rr_13_the_whole_body_has_five_seconds(server, trickle):
    with server.raw() as connection:
        started = time.monotonic()
        connection.sendall(head(server, 1000) + b"x" * 10)
        if trickle:
            connection.settimeout(1)
            while True:
                try:
                    answer = ended(connection)
                    break
                except TimeoutError:
                    assert time.monotonic() - started < 20
                    try:
                        connection.sendall(b"x")
                    except OSError:
                        answer = b""
                        break
        else:
            answer = ended(connection)
        took = time.monotonic() - started
    print(f"body given up after {took:.1f} s")
    # The connection is ended; with TLS the refusal may not reach the sender.
    assert 4 < took < 8
    assert not answer or answer.split()[1] == b"400"
    assert send(server.connect(), server, post(attributes()))[0] == 200


@pytest.mark.parametrize("holders", ["both kinds", "strangers only"])
def test_rr_13_entry_checks_are_answered_beside_slow_and_many_posts(server, holders):
    time.sleep(1.1)  # past the last test's rate
    held = []
    for index in range(24):
        connection = server.raw()
        # Half with the credential and a body that never comes, half without.
        stranger = holders == "strangers only" or index % 2 == 0
        connection.sendall(
            head(server, 1000, credential="x" * 43 if stranger else None) + b"x"
        )
        held.append(connection)
    stop, statuses = threading.Event(), []

    def flood():
        body = post(*[attributes()] * 512)
        while not stop.is_set():
            try:
                statuses.append(send(server.connect(), server, body)[0])
            except OSError:
                pass

    thread = threading.Thread(target=flood)
    thread.start()
    try:
        took = []
        for _ in range(30):
            connection = server.connect()
            started = time.monotonic()
            connection.request(
                "POST", "/internal/runtime/installed/entry", b"{}",
                {"Content-Type": "application/json"},
            )
            answer = connection.getresponse()
            answer.read()
            took.append(time.monotonic() - started)
            assert answer.status in (401, 403)
            time.sleep(0.05)
    finally:
        stop.set()
        thread.join()
        for connection in held:
            connection.close()
    print(f"entry checks beside posts: longest {max(took):.3f} s, post answers {set(statuses)}")
    assert max(took) < 7
    assert set(statuses) <= {200, 429}
    if holders == "strangers only":
        assert 200 in statuses


def test_rr_13_the_server_log_holds_no_credential_and_no_body(server):
    send(server.connect(), server, b"CANARY-BODY")
    time.sleep(0.5)
    text = server.output.read_text()
    assert receiver.PATH in text
    assert server.credential not in text and "CANARY" not in text
    assert "Traceback" not in text
