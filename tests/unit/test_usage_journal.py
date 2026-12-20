"""Every request is recorded as it returns, even when a turn or build stops (UJ-01 to UJ-12).

Cases: tests/unit/usage-journal-cases.md. Stand-in gateway and server on loopback.
"""

import json
import os
import threading
import time
import uuid
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from components.cli import knowledge_model, usage, usage_journal, usage_relay
from components.cli.credential_profile import Credential, opened

GRANT = "kpc_" + "g" * 43
TOKEN = "kpc_" + "a" * 43
REFRESH = "r" * 32
CANARY = "CANARY-4b1e"
CHAT = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
USAGE = {"prompt_tokens": 10, "completion_tokens": 5}


class Keeplane(BaseHTTPRequestHandler):
    """A stand-in server: counts a report with an ID once, like the real one."""

    state = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.respond(
            200, {"id": self.state.actor, "username": "d", "role": "developer"}
        )

    def do_POST(self):
        state = self.state
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/api/runtime/usage":
            self.respond(200, {"project_id": body["project_id"], "name": "n"})
            return
        state.posts.append(body)
        if state.status == 204 or state.apply_then_fail:
            ident = body.get("report_id")
            if ident is None or ident not in state.seen:
                state.seen.add(ident)
                state.added.append(body)
        status = 503 if state.apply_then_fail else state.status
        self.respond(status, b"")

    def respond(self, status, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def server(tmp_path):
    state = SimpleNamespace(
        actor=str(uuid.uuid4()),
        posts=[],
        added=[],
        seen=set(),
        status=204,
        apply_then_fail=False,
    )
    Keeplane.state = state
    http = ThreadingHTTPServer(("127.0.0.1", 0), Keeplane)
    threading.Thread(
        target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    state.issuer = "http://127.0.0.1:%d" % http.server_port
    state.profile = tmp_path / "profile"
    state.folder = tmp_path / usage_journal.FOLDER
    state.project = str(uuid.uuid4())
    with opened(state.profile, create=True) as store:
        store.save(Credential(state.issuer, state.actor, TOKEN, REFRESH))
        state.credential = store.load()
    yield state
    http.shutdown()
    http.server_close()


class Provider(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    script = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        status, payload = type(self).script()
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def provider():
    Provider.script = lambda: (200, {**CHAT, "usage": USAGE})
    http = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(
        target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    yield SimpleNamespace(url="http://127.0.0.1:%d/v1" % http.server_port)
    http.shutdown()
    http.server_close()


def start(server, actor=None, issuer=None):
    return usage_journal.Journal.start(
        server.profile, issuer or server.issuer, server.project, actor or server.actor
    )


def left(server):
    return sorted(server.folder.glob("*.jsonl")) if server.folder.exists() else []


def recover(server):
    return usage_journal.recover(server.profile, server.credential)


def through(relay, **fields):
    import http.client
    from urllib.parse import urlsplit

    url = urlsplit(relay.url)
    connection = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
    body = json.dumps({"model": "m", "messages": [], **fields}).encode()
    connection.request(
        "POST",
        "/v1/chat/completions",
        body,
        {"Authorization": "Bearer " + GRANT, "Content-Type": "application/json"},
    )
    answer = connection.getresponse()
    return answer.status, answer.read()


def totals(server):
    rows = {}
    for body in server.added:
        row = rows.setdefault(body["model"], {})
        for name, value in body.items():
            if isinstance(value, int) and not isinstance(value, bool):
                row[name] = row.get(name, 0) + value
    return rows


# UJ-01 A build that stops after two answered requests has already recorded both.
def test_uj_01_a_build_is_recorded_as_each_request_returns(
    server, provider, monkeypatch
):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    monkeypatch.setattr(knowledge_model, "account", lambda *a: {"id": server.actor})
    monkeypatch.setattr(knowledge_model, "register", lambda *a: None)
    monkeypatch.setattr(knowledge_model, "models", lambda *a: {"models": [{"id": "m"}]})
    monkeypatch.setattr(knowledge_model.coding, "chosen_model", lambda *a: "m")
    monkeypatch.setattr(
        knowledge_model.server_connection,
        "prompt_caching_answer",
        lambda *a: (False, None),
    )
    monkeypatch.setattr(
        knowledge_model.project_identity,
        "resolve",
        lambda *a: SimpleNamespace(id=server.project, name="n"),
    )
    with pytest.raises(RuntimeError):
        with knowledge_model.connected(
            server.profile, server.project, "n", "m", provider.url, ".", print
        ) as (client, report):
            client.complete_once("s", "u")
            client.complete_once("s", "u")
            assert len(server.added) == 2  # both are on the server before the stop
            raise RuntimeError("the build stops")
    assert [row["requests"] for row in server.added] == [1, 1]
    assert totals(server)["m"]["input_tokens"] == 20
    assert all(row["report_id"] for row in server.added)
    # The journal is kept until the build says it is done; the next command clears it.
    assert len(left(server)) == 1
    recover(server)
    assert len(server.posts) == 2 and left(server) == []


def test_uj_01_a_finished_build_leaves_nothing_and_sends_nothing_twice(
    server, provider, monkeypatch
):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    client = knowledge_model.Gateway(provider.url, server.project, TOKEN, "m")
    journal = start(server)
    client.journal = journal
    client.reporter = lambda rows, numbers: usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, numbers
    )
    client.complete_once("s", "u")
    assert client.finish() == ""
    journal.close(remove=not client.unsent)
    assert len(server.posts) == 1 and left(server) == []


# UJ-02 A turn that was killed leaves its journal; the next command reports it once.
def test_uj_02_a_killed_turn_is_reported_once_by_the_next_command(server):
    journal = start(server)
    first = journal.sent("m")
    journal.answered(first, True, (6, 0, 4, 5, True), True, Decimal("0.5"), 2)
    second = journal.sent("m")
    journal.answered(second, True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()  # the process is gone; its file stays
    [path] = left(server)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(server.folder.stat().st_mode & 0o777) == "0o700"
    recover(server)
    [row] = server.added
    assert (row["requests"], row["input_tokens"], row["output_tokens"]) == (2, 20, 10)
    assert row["cache_read_tokens"] == 4
    assert (row["provider_charge_usd"], row["provider_charge_requests"]) == ("0.5", 1)
    assert left(server) == []
    recover(server)
    assert len(server.posts) == 1


# UJ-03 A request sent and never answered is one estimated request.
def test_uj_03_a_request_never_answered_is_reported_as_estimated(server):
    journal = start(server)
    done = journal.sent("m")
    journal.answered(done, True, (30, 0, 0, 8, True), True, None, 2)
    journal.sent("m")  # sent, and the process died before the answer
    journal.close()
    recover(server)
    [row] = server.added
    assert row["requests"] == 2 and row["requests_without_usage"] == 1
    assert row["requests_estimated"] == 1
    # Priced at the dearest request of its model: the answered one.
    assert (row["input_tokens"], row["output_tokens"]) == (60, 16)


def test_uj_03_with_no_request_to_price_it_by_it_adds_no_tokens(server):
    journal = start(server)
    journal.sent("m")
    journal.close()
    recover(server)
    [row] = server.added
    assert (row["requests"], row["requests_without_usage"]) == (1, 1)
    assert (row.get("requests_estimated", 0), row["input_tokens"]) == (0, 0)


def test_uj_03_a_refused_request_is_not_counted(server):
    journal = start(server)
    journal.answered(journal.sent("m"), False, status=4)
    journal.close()
    recover(server)
    assert server.posts == [] and left(server) == []


# UJ-04 The same report ID counts once at the server, however often it is sent.
def test_uj_04_a_report_the_server_applied_but_not_confirmed_is_not_added_twice(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    server.apply_then_fail = True
    warning, accepted = usage_journal.report(
        journal,
        server.issuer,
        server.project,
        TOKEN,
        {
            "m": {
                **dict.fromkeys(usage_relay.COUNTS, 0),
                "requests": 1,
                "input_tokens": 10,
                "output_tokens": 5,
            }
        },
    )
    assert "couldn't record" in warning and not accepted
    journal.close()  # the next command finds it
    assert len(left(server)) == 1
    server.apply_then_fail = False
    recover(server)
    assert len(server.posts) == 2
    assert server.posts[0]["report_id"] == server.posts[1]["report_id"]
    assert len(server.added) == 1 and left(server) == []


# UJ-05 A journal for another account or server is left alone.
@pytest.mark.parametrize("other", ["actor", "issuer"])
def test_uj_05_another_account_or_server_is_left_alone(server, other):
    journal = start(
        server,
        actor=str(uuid.uuid4()) if other == "actor" else None,
        issuer="http://127.0.0.1:1" if other == "issuer" else None,
    )
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()
    recover(server)
    assert server.posts == [] and len(left(server)) == 1
    # Unless it is more than 30 days old: it can't be reported, and goes.
    old = time.time() - 31 * 24 * 3600
    os.utime(left(server)[0], (old, old))
    recover(server)
    assert server.posts == [] and left(server) == []


def test_uj_05_an_old_journal_of_this_account_is_reported_then_removed(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()
    old = time.time() - 31 * 24 * 3600
    os.utime(left(server)[0], (old, old))
    server.status = 503  # even when it can't be reported
    recover(server)
    assert left(server) == []


def test_uj_05_a_journal_that_is_still_running_is_not_touched(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    recover(server)
    assert server.posts == [] and len(left(server)) == 1
    journal.close(remove=True)


# UJ-06 A linked or open folder, and a file that isn't ours, are refused.
def test_uj_06_a_symlinked_folder_is_refused(server, tmp_path):
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o700)
    server.folder.symlink_to(real)
    journal = start(server)
    assert not journal.usable
    journal.sent("m")
    journal.close()
    assert list(real.iterdir()) == []
    # Even a journal that is there is not read through the link.
    (real / (str(uuid.uuid4()) + ".jsonl")).write_text("{}\n")
    recover(server)
    assert server.posts == [] and len(list(real.iterdir())) == 1
    with pytest.raises(usage_journal.JournalError):
        usage_journal.open_folder(server.profile, False)


def test_uj_06_a_folder_others_can_read_or_a_loose_file_is_refused(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()
    [path] = left(server)
    path.chmod(0o644)
    recover(server)
    assert server.posts == [] and path.exists()
    path.chmod(0o600)
    server.folder.chmod(0o755)
    recover(server)
    assert server.posts == []
    assert not start(server).usable
    server.folder.chmod(0o700)
    recover(server)
    assert len(server.posts) == 1


def test_uj_06_a_journal_that_cannot_be_written_never_fails_the_unit(
    server, monkeypatch
):
    journal = start(server)
    monkeypatch.setattr(
        usage_journal, "write_all", lambda *a: (_ for _ in ()).throw(OSError("full"))
    )
    number = journal.sent("m")
    journal.answered(number, True, (1, 0, 0, 1, True), True, None, 2)
    assert number == 1 and not journal.usable and left(server) == []


# UJ-07 The journal holds numbers and the model's name, nothing else.
def test_uj_07_the_journal_holds_no_secret_or_text(server, provider):
    Provider.script = lambda: (500, {"error": {"message": CANARY}})
    journal = start(server)
    with usage_relay.Relay(provider.url, grant=GRANT, journal=journal) as relay:
        assert through(relay, messages=[{"role": "user", "content": CANARY}])[0] == 500
        Provider.script = lambda: (
            200,
            {**CHAT, "usage": USAGE, "choices": [{"message": {"content": CANARY}}]},
        )
        assert through(relay, messages=[{"role": "user", "content": CANARY}])[0] == 200
        Provider.script = lambda: (400, {"error": CANARY})
        assert through(relay)[0] == 400
    [path] = left(server)
    text = path.read_text()
    for secret in (CANARY, GRANT, TOKEN, REFRESH, "Bearer", "messages", "content"):
        assert secret not in text
    events = [json.loads(line) for line in text.splitlines()]
    header = events[0]
    assert set(header) == {
        "event",
        "format",
        "id",
        "issuer",
        "project_id",
        "actor_id",
        "started",
    }
    assert {e["event"] for e in events} == {"header", "sent", "answered"}
    assert all(
        set(e)
        <= {
            "event",
            "n",
            "model",
            "at",
            "counted",
            "status",
            "found",
            "reported",
            "charge",
        }
        for e in events[1:]
    )
    assert [e["counted"] for e in events if e["event"] == "answered"] == [
        True,
        True,
        False,
    ]
    journal.close()


def test_uj_02_a_finished_turn_reports_what_the_relay_counted_and_leaves_nothing(
    server, provider
):
    journal = start(server)
    with usage_relay.Relay(provider.url, grant=GRANT, journal=journal) as relay:
        assert through(relay)[0] == 200
        assert through(relay)[0] == 200
    warning, accepted = usage_journal.report(
        journal,
        server.issuer,
        server.project,
        TOKEN,
        relay.usage(),
        provider_kind="other",
    )
    journal.close(remove=accepted)
    assert warning == "" and accepted and left(server) == []
    [row] = server.added
    assert (row["requests"], row["input_tokens"], row["provider_kind"]) == (
        2,
        20,
        "other",
    )
    assert str(uuid.UUID(row["report_id"]))


# UJ-08 A turn cancelled while a request is in flight counts that request.
def test_uj_08_a_request_in_flight_when_the_turn_is_cut_counts_as_estimated(server):
    release, arrived = threading.Event(), threading.Event()

    class Slow(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            arrived.set()
            release.wait(10)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(
        target=http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    journal = start(server)
    relay = usage_relay.Relay(
        "http://127.0.0.1:%d/v1" % http.server_port, grant=GRANT, journal=journal
    )
    relay.__enter__()
    caller = threading.Thread(target=lambda: through_quiet(relay), daemon=True)
    caller.start()
    assert arrived.wait(5)
    relay.close(wait=0)
    rows = relay.usage()
    release.set()
    caller.join(5)
    http.shutdown()
    http.server_close()
    assert rows["m"]["requests"] == 1 and rows["m"]["requests_without_usage"] == 1
    journal.close()
    recover(server)
    [row] = server.added
    assert (row["requests"], row["requests_without_usage"]) == (1, 1)


def through_quiet(relay):
    try:
        through(relay)
    except OSError:
        pass


# UJ-09 An older CLI's report has no ID and is still added.
def test_uj_09_a_report_without_an_id_is_sent_as_before(server):
    row = {**dict.fromkeys(usage_relay.COUNTS, 0), "requests": 1, "input_tokens": 5}
    assert usage.report_turn(server.issuer, server.project, TOKEN, {"m": row}) == ""
    assert "report_id" not in server.posts[0]


# UJ-10 Signed-in commands recover before they read usage.
def test_uj_10_keeplane_usage_recovers_first(server, monkeypatch):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()
    order = []
    monkeypatch.setattr(
        usage,
        "fetch",
        lambda *a: (
            order.append(len(server.posts))
            or (_ for _ in ()).throw(usage.ConnectionError("stop"))
        ),
    )
    with pytest.raises(usage.ConnectionError):
        usage.show(server.profile)
    assert order == [1] and left(server) == []
