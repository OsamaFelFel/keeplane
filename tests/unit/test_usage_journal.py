"""Every request is recorded as it returns, even when a turn or build stops (UJ-01 to UJ-12).

Cases: tests/unit/usage-journal-cases.md. Stand-in gateway and server on loopback.
"""

import http.client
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
        if state.mode is not None:
            mode = state.mode()
        elif state.apply_then_fail:
            mode = "lost"
        else:
            mode = "ok" if state.status == 204 else "down"
        if mode in ("ok", "lost"):
            ident = body.get("report_id")
            if ident is None or ident not in state.seen:
                state.seen.add(ident)
                state.added.append(body)
        self.respond(204 if mode == "ok" else 503, b"")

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
        mode=None,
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
    assert (row["provider_charge_usd"], row["provider_charge_requests"]) == ("0.50000000", 1)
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


def build_wiring(server, provider, monkeypatch):
    """A build's client, wired as ``connected`` wires it."""
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    client = knowledge_model.Gateway(provider.url, server.project, TOKEN, "m")
    journal = start(server)
    client.journal = journal
    client.reporter = lambda rows, numbers: usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, numbers
    )
    client.retry = lambda: usage_journal.send_pending(journal, server.issuer, TOKEN)
    return client, journal


def requests_added(server):
    return sum(body["requests"] for body in server.added)


# UJ-11 A request is in one report for ever (the rule behind the two fixes below).
def test_uj_11_a_reply_lost_after_the_write_is_not_added_again(
    server, provider, monkeypatch
):
    client, journal = build_wiring(server, provider, monkeypatch)
    server.apply_then_fail = True
    client.complete_once("s", "u")  # applied, answer lost
    server.apply_then_fail = False
    client.complete_once("s", "u")
    assert client.finish() == ""
    journal.close(remove=not client.unsent)
    assert requests_added(server) == 2 and left(server) == []
    assert len({body["report_id"] for body in server.posts}) == 2


def test_uj_11_a_server_down_for_the_whole_build_then_one_recovery(
    server, provider, monkeypatch
):
    client, journal = build_wiring(server, provider, monkeypatch)
    server.status = 503
    client.complete_once("s", "u")
    client.complete_once("s", "u")
    assert "couldn't record" in client.finish()
    journal.close(remove=not client.unsent)  # left for the next command
    server.status = 204
    recover(server)
    assert requests_added(server) == 2 and left(server) == []
    recover(server)
    assert requests_added(server) == 2


def test_uj_11_overlapping_reports_in_an_old_journal_are_not_all_sent(server):
    journal = start(server)
    for _ in range(2):
        journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    journal.close()
    [path] = left(server)
    lines = []
    for numbers in ([1], [2], [1, 2]):
        ident = usage_journal.report_id(journal.id, "m", numbers)
        lines.append(
            {"event": "reporting", "id": ident, "model": "m", "numbers": numbers}
        )
    with path.open("ab") as handle:
        for line in lines:
            handle.write(usage_journal.whole_line(line))
    recover(server)
    assert requests_added(server) == 2 and left(server) == []


def test_uj_11_a_journal_may_not_write_overlapping_reports(server):
    journal = start(server)
    journal.sent("m")
    journal.sent("m")
    journal.reporting(str(uuid.uuid4()), "m", [1], {})
    with pytest.raises(AssertionError):
        journal.reporting(str(uuid.uuid4()), "m", [1, 2], {})
    journal.close(remove=True)


@pytest.mark.parametrize("seed", range(40))
def test_uj_11_whatever_fails_the_server_total_is_the_requests_made(
    server, provider, monkeypatch, seed
):
    import random

    chance = random.Random(seed)
    server.mode = lambda: chance.choice(["ok", "ok", "lost", "down"])
    client, journal = build_wiring(server, provider, monkeypatch)
    made = chance.randint(1, 6)
    for _ in range(made):
        client.complete_once("s", "u")
        if chance.random() < 0.3:
            client.finish()
    client.finish()
    journal.close(remove=not client.unsent)
    server.mode = None
    server.status = 204
    for _ in range(3):  # every report has finally succeeded
        recover(server)
    assert requests_added(server) == made and left(server) == []


# UJ-12 A report is sent again as it was, with what it carried.
def test_uj_12_a_recovered_turn_report_keeps_its_timed_out_mark_and_figures(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    rows = {
        "m": {
            **dict.fromkeys(usage_relay.COUNTS, 0),
            "requests": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "trimmed_chars": 40,
            "trimmed_results": 2,
            "trim_mode": "trim",
        },
        "stored": {
            **dict.fromkeys(usage_relay.COUNTS, 0),
            "stored_answer_hits": 2,
            "saved_input_tokens": 9,
            "saved_output_tokens": 3,
        },
    }
    server.status = 503
    warning, accepted = usage_journal.report(
        journal,
        server.issuer,
        server.project,
        TOKEN,
        rows,
        timed_out=True,
        provider_kind="other",
        trimming=True,
        stored=True,
    )
    assert not accepted
    journal.close()
    first = list(server.posts)
    server.status = 204
    recover(server)
    assert server.added == first  # the same payloads, verbatim, with the same IDs
    assert first[0]["timed_out_turns"] == 1 and first[0]["trimmed_chars"] == 40
    assert {b["model"] for b in server.added} == {"m", "stored"}
    assert left(server) == []


def test_uj_12_a_report_holds_no_secret_or_text(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    server.status = 503
    usage_journal.report(
        journal,
        server.issuer,
        server.project,
        TOKEN,
        {"m": {**dict.fromkeys(usage_relay.COUNTS, 0), "requests": 1}},
    )
    journal.close()
    text = left(server)[0].read_text()
    assert TOKEN not in text and REFRESH not in text and "reporting" in text


# UJ-13 Recovery is quick, and an old journal is handled with care.
def test_uj_13_recovery_stops_at_its_time_limits(server, monkeypatch):
    for _ in range(3):
        journal = start(server)
        journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
        journal.close()
    timeouts = []
    real = usage.send_payload
    monkeypatch.setattr(
        usage,
        "send_payload",
        lambda *a, **k: timeouts.append(k.get("timeout")) or real(*a, **k),
    )
    recover(server)
    assert timeouts and all(0 < t <= usage_journal.POST_SECONDS for t in timeouts)
    assert usage_journal.TOTAL_SECONDS <= 15 and usage_journal.POST_SECONDS <= 5
    for _ in range(3):
        journal = start(server)
        journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
        journal.close()
    monkeypatch.setattr(usage_journal, "TOTAL_SECONDS", 0)
    before = len(server.posts)
    recover(server)
    assert len(server.posts) == before and len(left(server)) == 3  # left for the next


def test_uj_13_an_old_journal_sends_only_requests_no_report_covers(server):
    journal = start(server)
    for _ in range(2):
        journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, None, 2)
    server.status = 503
    usage_journal.report(
        journal,
        server.issuer,
        server.project,
        TOKEN,
        {
            "m": {
                **dict.fromkeys(usage_relay.COUNTS, 0),
                "requests": 1,
                "input_tokens": 10,
            }
        },
        numbers={"m": [1]},
    )
    journal.close()
    old = time.time() - 31 * 24 * 3600
    os.utime(left(server)[0], (old, old))
    server.status = 204
    before = len(server.posts)
    recover(server)
    # Report {1} was never accepted and is not sent that late; request 2 is.
    assert [b["requests"] for b in server.posts[before:]] == [1]
    assert left(server) == []


def test_uj_13_a_count_or_charge_that_cannot_be_used_is_dropped(server):
    journal = start(server)
    number = journal.sent("m")
    journal.close()
    [path] = left(server)
    with path.open("ab") as handle:
        handle.write(
            usage_journal.whole_line(
                {
                    "event": "answered",
                    "n": number,
                    "counted": True,
                    "found": [10, 0, 0, 5, True],
                    "reported": True,
                    "charge": "1e999999999",
                    "status": 2,
                }
            )
        )
    recover(server)
    [row] = server.added
    assert row["requests"] == 1 and "provider_charge_usd" not in row
    assert left(server) == []


# UJ-14 A build cut off while a request is in flight still records that request.
class Cut:
    def __init__(self, error):
        self.error = error

    def open(self, *args, **kwargs):
        raise self.error


def interrupted_build(server, monkeypatch, error, model="m"):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    monkeypatch.setattr(knowledge_model, "build_opener", lambda *a: Cut(error))
    client = knowledge_model.Gateway("http://127.0.0.1:9/v1", server.project, TOKEN, model)
    journal = start(server)
    client.journal = journal
    client.reporter = lambda rows, numbers: usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, numbers
    )
    client.retry = lambda: usage_journal.send_pending(journal, server.issuer, TOKEN)
    try:
        client.complete_once("s", "u")
    finally:
        # What keeplane's build command does when the build ends, however it ends.
        client.finish()
        journal.close(remove=client.clean())


@pytest.mark.parametrize(
    "error",
    [KeyboardInterrupt(), http.client.IncompleteRead(b"x"), RuntimeError("stop")],
    ids=["interrupt", "incomplete-read", "other"],
)
def test_uj_14_an_interrupted_build_request_is_counted_once_as_estimated(
    server, monkeypatch, error
):
    with pytest.raises(type(error)):
        interrupted_build(server, monkeypatch, error)
    [row] = server.added
    assert row["requests"] == 1 and row["requests_without_usage"] == 1
    assert len(server.posts) == 1 and left(server) == []
    assert str(uuid.UUID(row["report_id"]))


def test_uj_14_a_request_answered_before_the_cut_is_not_counted_twice(server, provider, monkeypatch):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    client = knowledge_model.Gateway(provider.url, server.project, TOKEN, "m")
    journal = start(server)
    client.journal = journal
    client.reporter = lambda rows, numbers: usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, numbers
    )
    client.retry = lambda: usage_journal.send_pending(journal, server.issuer, TOKEN)
    client.complete_once("s", "u")
    assert client.finish() == "" and client.finish() == ""
    journal.close(remove=True)
    assert len(server.posts) == 1


# UJ-15 A recovered report keeps its figures for a long model id.
def test_uj_15_a_long_model_id_keeps_its_stored_figures(server):
    model = "x" * 200
    journal = start(server)
    journal.answered(journal.sent(model), True, (10, 0, 0, 5, True), True, None, 2)
    rows = {
        model: {
            **dict.fromkeys(usage_relay.COUNTS, 0),
            "requests": 1,
            "input_tokens": 10,
            "output_tokens": 5,
            "trimmed_chars": 40,
            "trimmed_results": 2,
            "trim_mode": "trim",
        }
    }
    server.status = 503
    usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, timed_out=True,
        provider_kind="other", trimming=True,
    )
    journal.close()
    first = list(server.posts)
    server.status = 204
    recover(server)
    assert server.added == first
    assert first[0]["model"] == model and first[0]["timed_out_turns"] == 1
    assert first[0]["trimmed_chars"] == 40


def test_uj_15_a_payload_for_another_project_or_with_a_wrong_type_is_refused():
    project, ident = str(uuid.uuid4()), str(uuid.uuid4())
    good = {"model": "m" * 256, "project_id": project, "report_id": ident, "requests": 1}
    check = usage_journal.checked_payload
    assert check(good, "m" * 256, project, ident) == good
    assert check(good, "m" * 256, str(uuid.uuid4()), ident) is None
    assert check({**good, "requests": [1]}, "m" * 256, project, ident) is None
    assert check({**good, "provider_charge_usd": "9" * 65}, "m" * 256, project, ident) is None


# UJ-16 finish() with a reporter and no retry does not fail.
def test_uj_16_finish_with_no_retry_leaves_the_numbers_unsent():
    client = knowledge_model.Gateway("http://127.0.0.1:9/v1", "p", TOKEN, "m")
    client.reporter = lambda rows, numbers: ("", True)
    client.unsent.add(1)
    client.warning = "kept"
    assert client.finish() == "kept"


# UJ-17 A cut during a request's own report, or a failed re-send, loses nothing.
def finished_build(server, provider, monkeypatch, cut=None, down=False):
    """A build of one request that is cut or fails while it reports; then its end."""
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    client = knowledge_model.Gateway(provider.url, server.project, TOKEN, "m")
    journal = start(server)
    client.journal = journal
    client.reporter = lambda rows, numbers: usage_journal.report(
        journal, server.issuer, server.project, TOKEN, rows, numbers
    )
    client.retry = lambda: usage_journal.send_pending(journal, server.issuer, TOKEN)
    real = usage.send_payload
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1 and cut is not None:
            raise cut
        if down:
            return False
        return real(*args, **kwargs)

    monkeypatch.setattr(usage, "send_payload", post)
    try:
        client.complete_once("s", "u")
    except KeyboardInterrupt:
        pass
    finally:
        client.finish()
        journal.close(remove=client.clean())
    return client


def test_uj_17_a_cut_in_the_requests_own_report_is_sent_once_at_the_end(
    server, provider, monkeypatch
):
    finished_build(server, provider, monkeypatch, cut=KeyboardInterrupt())
    assert len(server.added) == 1 and left(server) == []
    recover(server)
    assert len(server.added) == 1


def test_uj_17_a_failed_resend_keeps_the_journal_and_recovery_counts_once(
    server, provider, monkeypatch
):
    finished_build(server, provider, monkeypatch, cut=KeyboardInterrupt(), down=True)
    assert server.added == [] and len(left(server)) == 1
    monkeypatch.undo()
    recover(server)
    assert len(server.added) == 1 and left(server) == []
    recover(server)
    assert len(server.added) == 1


def test_uj_17_a_cut_before_the_report_is_written_is_left_for_recovery(
    server, provider, monkeypatch
):
    monkeypatch.setattr(knowledge_model.request_settings, "for_model", lambda m: {})
    client = knowledge_model.Gateway(provider.url, server.project, TOKEN, "m")
    journal = start(server)
    client.journal = journal

    def cut(rows, numbers):
        raise KeyboardInterrupt

    client.reporter = cut
    client.retry = lambda: usage_journal.send_pending(journal, server.issuer, TOKEN)
    with pytest.raises(KeyboardInterrupt):
        client.complete_once("s", "u")
    assert client.finish() == "" and not client.clean()
    journal.close(remove=client.clean())
    assert len(left(server)) == 1
    recover(server)
    assert len(server.added) == 1 and left(server) == []


def test_uj_17_a_long_charge_is_rounded_to_eight_places_in_the_payload(server):
    journal = start(server)
    journal.answered(journal.sent("m"), True, (10, 0, 0, 5, True), True, Decimal("0.123456789012345678901234567890"), 2)
    server.status = 503
    usage_journal.report(
        journal, server.issuer, server.project, TOKEN,
        {"m": {**dict.fromkeys(usage_relay.COUNTS, 0), "requests": 1,
               "provider_charge_usd": "0.123456789012345678901234567890",
               "provider_charge_requests": 1}},
    )
    journal.close()
    assert server.posts[0]["provider_charge_usd"] == "0.12345679"
    server.status = 204
    recover(server)
    assert server.added[-1]["provider_charge_usd"] == "0.12345679"
