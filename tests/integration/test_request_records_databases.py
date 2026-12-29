"""Request records on SQLite and PostgreSQL, each in a separate app process.

Cases RR-14 and RR-16 in tests/unit/request-records-cases.md. PostgreSQL cases
run when ``KEEPLANE_TEST_POSTGRES_*`` names a disposable server (CI's
PostgreSQL job sets them); elsewhere they are skipped.
"""

import json
import os
import secrets
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from tests.integration import test_audit_persistence as persistence

PROCESS = persistence.ROOT / "tests/fixtures/request_records_process.py"
database = persistence.database


class Proxy:
    """Between the app and PostgreSQL, so that the server can stop answering."""

    def __init__(self, host, port):
        self.server = (host, int(port))
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.silent = threading.Event()
        self.held = []
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            if self.silent.is_set():
                self.held.append(client)
                continue
            upstream = socket.create_connection(self.server)
            for source, target in ((client, upstream), (upstream, client)):
                threading.Thread(target=self.copy, args=(source, target), daemon=True).start()

    def copy(self, source, target):
        try:
            while data := source.recv(65536):
                while self.silent.is_set():
                    threading.Event().wait(0.05)
                target.sendall(data)
        except OSError:
            pass
        for side in (source, target):
            side.close()

    def close(self):
        self.listener.close()
        for client in self.held:
            client.close()


@pytest.fixture
def app(database, tmp_path):
    signing = tmp_path / "signing"
    signing.write_text(secrets.token_urlsafe(48))
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("KEEPLANE_", "DJANGO_"))
    }
    env.update(
        database,
        PYTHONPATH=os.pathsep.join(
            [str(persistence.ROOT / "components/control-plane"), str(persistence.ROOT)]
        ),
        PYTHONDONTWRITEBYTECODE="1",
        DJANGO_SETTINGS_MODULE="config.settings",
        DJANGO_SECRET_KEY_FILE=str(signing),
    )
    proxy = None
    if "KEEPLANE_DATABASE_HOST" in database:
        proxy = Proxy(database["KEEPLANE_DATABASE_HOST"], database.get("KEEPLANE_DATABASE_PORT", 5432))
        env.update(KEEPLANE_DATABASE_HOST="127.0.0.1", KEEPLANE_DATABASE_PORT=str(proxy.port))
    child = subprocess.Popen(
        [sys.executable, str(PROCESS)], cwd=persistence.ROOT, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )

    def ask(name, argument=None, seconds=120):
        child.stdin.write(json.dumps([name, argument]) + "\n")
        child.stdin.flush()
        ready, _, _ = select.select([child.stdout], [], [], seconds)
        line = child.stdout.readline() if ready else ""
        assert line, f"no answer to {name}: {child.stderr.read() if child.poll() is not None else ''}"
        return json.loads(line)

    try:
        ask("migrate", seconds=300)
        yield type("App", (), {"ask": staticmethod(ask), "proxy": proxy})
    finally:
        child.kill()
        child.wait(30)
        if proxy:
            proxy.close()


def test_rr_14_two_receivers_at_once_store_one_row_each(app):
    state = app.ask("races", 25)
    assert state["records"] == 25 and state["ids"] == 25
    assert state["counts"]["received"] + state["waiting"].get("received", 0) >= 25
    assert state["counts"]["received"] == 25 and state["counts"]["sent_again"] == 25


def test_rr_16_an_id_waits_at_most_its_limit_for_a_lock(app):
    first = app.ask("give")
    assert first["id"] and first["seconds"] < 0.25
    print(f"an id stored in {first['seconds'] * 1000:.0f} ms, its connection opened")
    held = app.ask("locked_give")
    print(f"a held lock: given up after {held['seconds'] * 1000:.0f} ms")
    assert held["id"] is None and held["seconds"] < 0.6
    state = app.ask("stored")
    assert state["ids"] == 2 and state["waiting"] == {"id_not_stored": 1}
    assert app.ask("give")["id"]
    assert app.ask("stored")["counts"]["id_not_stored"] == 1


def test_rr_16_a_server_that_does_not_answer_costs_the_id_in_time(app):
    if app.proxy is None:
        pytest.skip("SQLite has no server")
    assert app.ask("give")["id"]
    app.proxy.silent.set()
    try:
        times = [app.ask("give", seconds=30) for _ in range(12)]
    finally:
        app.proxy.silent.clear()
    assert all(result["id"] is None and result["seconds"] < 0.6 for result in times)
    # The server answers again: no writer stays stuck.
    deadline = time.monotonic() + 30
    while not app.ask("give")["id"]:
        assert time.monotonic() < deadline
        time.sleep(0.5)
    print(f"a silent server: given up after at most {max(r['seconds'] for r in times) * 1000:.0f} ms")


def posts_beside_ids(app, senders, rounds, writers, pause):
    """600-record posts while ids are asked for; all of both must be stored."""
    result = app.ask("posts_beside_ids", [senders, rounds, writers, pause], seconds=600)
    print(
        f"{senders} sending: longest hold {result['longest_hold'] * 1000:.0f} ms, "
        f"{result['failed']} of {result['asked']} ids not stored, "
        f"longest {result['longest_id'] * 1000:.0f} ms, passed by at most "
        f"{result['passed_by']} of {result['transactions']} record transactions"
    )
    assert result["answers"] == ["200"] * (senders * rounds)
    assert result["records"] == 600 * senders * rounds
    assert result["failed"] == 0
    # Each post is written in 12 transactions of 50 records.
    assert result["transactions"] == 12 * senders * rounds
    if app.proxy is None:
        # On SQLite a record write holds the whole database; PostgreSQL's ids
        # do not wait for it. An id gets its turn between two of a post's
        # transactions, so fewer than one whole post's go before it.
        assert result["passed_by"] < 12


@pytest.fixture
def in_memory(database):
    """SQLite's file in memory: these cases judge waits for the lock, not a slow disk."""
    memory = "/dev/shm"
    if "KEEPLANE_SQLITE_PATH" not in database or not os.access(memory, os.W_OK):
        yield
        return
    with tempfile.TemporaryDirectory(dir=memory) as folder:
        database["KEEPLANE_SQLITE_PATH"] = os.path.join(folder, "keeplane.sqlite3")
        yield


def test_rr_16_writing_600_records_keeps_no_id_waiting(in_memory, app):
    posts_beside_ids(app, senders=1, rounds=3, writers=1, pause=0)
    if app.proxy is None:
        return
    # On PostgreSQL an id does not wait for a record write at all.
    held = app.ask("id_beside_a_held_write", seconds=600)
    assert held["held"] and held["committed_while_held"] == 600 * 3
    assert held["id"], "no id was given"
    assert held["before_release"], "the id waited for the record write"
    assert held["answers"] == ["200"] and held["records"] == 600 * 4


def test_rr_16_two_posts_sent_at_once_lose_no_id(in_memory, app):
    posts_beside_ids(app, senders=2, rounds=4, writers=4, pause=0.1)
