"""Ids at the entry check and the receiver, with the real application.

Cases RR-07 to RR-12, RR-14 and RR-15 in tests/unit/request-records-cases.md.
No gateway and no provider: the gateway's posts are made up in the shape of its
export (tests/support/record_posts.py).
"""

import hmac
import io
import contextlib
import json
import logging
import os
import runpy
import secrets
import sqlite3
import threading
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from accounts.models import User
from config import app_tls
from django.db import OperationalError, connection, connections
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from model_registry import views as model_views
from request_records import notice, receiver, store, tls
from request_records.gate import CREDENTIAL_FILE, ON
from request_records.models import IssuedRequestId, RecordCount, RequestRecord
from usage import totals

from tests.support.record_posts import attributes, post

from .test_held_request_records import PROMPT, with_detection


pytest_plugins = (
    "tests.integration.test_runtime_callback",
    "tests.integration.test_installed_runtime",
)
pytestmark = pytest.mark.django_db(transaction=True)

HEADER = "x-keeplane-request-id"
ENTRY = "/internal/runtime/installed/entry"


class Switch:
    def __init__(self):
        self.on = True

    def open(self):
        return self.on


@pytest.fixture
def records(request, tmp_path, monkeypatch, settings):
    """The TLS server's records with the gate held open (RR-06 covers the gate)."""
    if "installed" in request.fixturenames:
        request.getfixturevalue("installed")
    key = secrets.token_urlsafe(32)
    path = tmp_path / "record-key"
    path.write_text(key + "\n")
    path.chmod(0o600)
    monkeypatch.setattr(tls, "READER_FAILED", tmp_path / "reader-failed")
    if not Path(settings.RUNTIME_AUTHORIZER_KEY_FILE).is_file():
        callback = tmp_path / "callback-key"
        callback.write_text(secrets.token_urlsafe(32) + "\n")
        settings.RUNTIME_AUTHORIZER_KEY_FILE = str(callback)
    environ = {ON: "1", CREDENTIAL_FILE: str(path)}
    made = tls.Records(environ, gate=Switch())
    made.key, made.key_file, made.environ = key, path, environ
    return made


def entry(f, records=None, **body):
    """One entry check as it reaches the TLS server's application."""
    extra = {} if records is None else {tls.ENVIRON_KEY: records}
    return f.client.post(
        ENTRY,
        data=json.dumps({"project_id": f.project, "model_id": "private", **body}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer " + f.token,
        HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=f.key,
        **extra,
    )


class Body(io.BytesIO):
    reads = 0

    def read(self, *args):
        self.reads += 1
        return super().read(*args)


def deliver(records, body, credential=None, app=None, **environ):
    """One post to the receiver: (status, headers)."""
    request = {
        "PATH_INFO": receiver.PATH,
        "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/x-protobuf",
        "CONTENT_LENGTH": str(len(body)),
        "REMOTE_ADDR": "192.0.2.1",
        "wsgi.input": Body(body),
        receiver.HEADER: records.key if credential is None else credential,
        **environ,
    }
    request = {name: value for name, value in request.items() if value is not None}
    seen = []
    answer = list((app or records.receiver)(
        request, lambda line, headers: seen.append((line, dict(headers)))
    ))
    assert answer == [b""]
    line, headers = seen[0]
    return int(line.split()[0]), headers


def counted(records):
    """Every count, stored or still waiting."""
    found = dict(RecordCount.objects.values_list("name", "count"))
    for name, number in records.counts.pending().items():
        found[name] = found.get(name, 0) + number
    return {name: number for name, number in found.items() if number}


def issue(f, records):
    response = entry(f, records)
    assert response.status_code == 200
    return response[HEADER]


# RR-07 the entry check


def test_rr_07_an_allowed_request_gets_an_id_stored_as_keeplane_knows_it(installed, records):
    before = timezone.now()
    first, second = issue(installed, records), issue(installed, records)
    assert first != second and len(first) == 32 and int(first, 16) >= 0
    row = IssuedRequestId.objects.get(pk=first)
    assert (str(row.user_id), row.project_id, row.model_id, row.task, row.used) == (
        str(installed.actor["id"]), installed.project, "private", "", False)
    assert row.expires_at - row.issued_at == timedelta(hours=2)
    assert before <= row.issued_at <= timezone.now()


def test_rr_07_refused_final_and_operator_checks_get_no_id(installed, records):
    f = installed
    refused = entry(f, records, model_id="public")
    assert refused.status_code == 403 and HEADER not in refused
    final = f.client.post(
        "/internal/runtime/installed/selected",
        data=json.dumps({"project_id": f.project, "model_id": "private",
                         "definition_fingerprint": f.fp}),
        content_type="application/json", HTTP_AUTHORIZATION="Bearer " + f.token,
        HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=f.key, **{tls.ENVIRON_KEY: records},
    )
    assert final.status_code == 200 and HEADER not in final
    operator = f.client.post(
        "/internal/runtime/installed/operator-validation",
        data=json.dumps({"model_id": "private", "definition_fingerprint": f.fp}),
        content_type="application/json", **{tls.ENVIRON_KEY: records},
    )
    assert HEADER not in operator
    assert not IssuedRequestId.objects.exists()


def test_rr_07_a_request_held_back_gets_an_id_only_when_it_is_allowed(
    installed, records, monkeypatch
):
    with_detection(installed, monkeypatch)
    text = [{"role": "user", "content": PROMPT}]
    refused = entry(installed, records, model_id="public", messages=text)
    assert refused.status_code == 403 and HEADER not in refused
    assert not IssuedRequestId.objects.exists()
    allowed = entry(installed, records, messages=text)
    assert allowed.status_code == 200 and allowed[HEADER]
    assert IssuedRequestId.objects.count() == 1


@pytest.mark.parametrize("state", ["not wrapped", "gate closed", "no reader"])
def test_rr_07_without_records_the_check_touches_nothing(installed, records, state):
    if state == "gate closed":
        records.gate.on = False
    elif state == "no reader":
        records.read = None
    given = None if state == "not wrapped" else records
    with CaptureQueriesContext(connection) as queries:
        response = entry(installed, given)
    assert response.status_code == 200 and HEADER not in response
    assert not IssuedRequestId.objects.exists()
    assert not [q for q in queries if "request_records" in q["sql"]]
    assert not counted(records)


def test_rr_07_a_fault_in_records_never_changes_the_decision(installed, records, caplog):
    def broken():
        raise ValueError("CANARY")

    records.gate.open = broken
    response = entry(installed, records)
    assert response.status_code == 200 and HEADER not in response
    assert "CANARY" not in caplog.text


def test_rr_07_setting_off_leaves_the_tls_server_as_it_was():
    application = object()
    for value in (None, "", "0", "true", "yes"):
        environ = {} if value is None else {ON: value}
        assert tls.records_application(application, environ) is application


def test_rr_07_the_plain_server_gives_no_id(installed, records, monkeypatch):
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.setenv(app_tls.CLOSE_PLAIN, "1")
    monkeypatch.setenv(app_tls.ON, "1")
    monkeypatch.setenv(ON, "1")
    plain = runpy.run_path(str(Path(app_tls.__file__).with_name("wsgi.py")))["application"]
    assert ask(plain, ENTRY)[0] == "404 Not Found"
    assert not IssuedRequestId.objects.exists()


def ask(application, path, method="POST"):
    seen = []
    environ = {
        "PATH_INFO": path, "REQUEST_METHOD": method, "SERVER_NAME": "testserver",
        "SERVER_PORT": "80", "HTTP_HOST": "testserver", "wsgi.input": io.BytesIO(b""),
        "wsgi.url_scheme": "http", "CONTENT_LENGTH": "0",
    }
    body = b"".join(application(environ, lambda line, headers: seen.append((line, headers))))
    line, headers = seen[0]
    # The CSRF token and the date differ on every answer.
    return line, sorted(k for k, _ in headers), body


# RR-10 the receiver's address is the TLS server's alone


@pytest.mark.parametrize("closed", ["0", "1"])
def test_rr_10_the_plain_server_answers_the_address_as_any_unknown_path(monkeypatch, closed):
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.setenv(app_tls.CLOSE_PLAIN, closed)
    monkeypatch.setenv(ON, "1")
    plain = runpy.run_path(str(Path(app_tls.__file__).with_name("wsgi.py")))["application"]
    for method in ("GET", "POST"):
        unknown = ask(plain, receiver.PATH[:-4] + "none", method)
        assert ask(plain, receiver.PATH, method) == unknown


@pytest.mark.parametrize("value", [None, "1"])
def test_rr_10_the_tls_server_has_the_address_only_with_the_setting_on(monkeypatch, value, tmp_path):
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    monkeypatch.setenv(app_tls.CLOSE_PLAIN, "1")
    monkeypatch.setenv(app_tls.ON, "1")
    monkeypatch.setattr(tls, "READER_FAILED", tmp_path / "reader-failed")
    if value:
        monkeypatch.setenv(ON, value)
    else:
        monkeypatch.delenv(ON, raising=False)
    served = runpy.run_path(str(Path(app_tls.__file__).with_name("tls_wsgi.py")))["application"]
    status = ask(served, receiver.PATH)[0]
    if value:
        # No credential exists, so the gate is closed.
        assert status == "403 Forbidden"
    else:
        assert ask(served, receiver.PATH) == ask(served, receiver.PATH[:-4] + "none")
        assert status == "404 Not Found"


# RR-08 what a record can and cannot do


def test_rr_08_a_record_is_stored_under_who_the_id_was_given_to(installed, records):
    request_id = issue(installed, records)
    other = User.objects.create(username="somebody-else", role="developer")
    pairs = attributes(
        request_id,
        gen_ai__usage__cache_read__input_tokens=4,
        gen_ai__usage__cache_creation__input_tokens=3,
        gen_ai__usage__reasoning_tokens=20,
    ) + [("user_id", str(other.pk)), ("project_id", "another"), ("task", "theirs")]
    assert deliver(records, post(pairs)) == (
        200, {"Content-Length": "0", "Cache-Control": "no-store",
              "Content-Type": "application/x-protobuf"})
    row = RequestRecord.objects.get()
    assert (str(row.user_id), row.project_id, row.model_id, row.task) == (
        str(installed.actor["id"]), installed.project, "private", "")
    assert (row.provider, row.status, row.input_tokens, row.output_tokens) == (
        "openai", 200, 11, 7)
    assert (row.cache_read_tokens, row.cache_creation_tokens, row.reasoning_tokens) == (4, 3, 20)
    assert row.price_usd == Decimal("0.000138")
    assert IssuedRequestId.objects.get(pk=request_id).used
    assert counted(records) == {"received": 1, "unknown_field": 3}


def test_rr_08_a_record_of_a_request_refused_at_the_final_check_is_kept(installed, records):
    request_id = issue(installed, records)
    refused = attributes(
        request_id, http__response__status_code=403, gen_ai__usage__input_tokens=None,
        gen_ai__usage__output_tokens=None, agw__ai__usage__cost__total=None,
        reason="ExtAuth",
    )
    assert deliver(records, post(refused))[0] == 200
    row = RequestRecord.objects.get()
    assert row.status == 403
    assert row.input_tokens is row.output_tokens is row.price_usd is None
    later = timezone.now() + timedelta(hours=3)
    assert IssuedRequestId.objects.filter(expires_at__lte=later, used=False).count() == 0


def test_rr_08_each_record_is_judged_alone_and_counted_by_reason(installed, records):
    good, expired, unused = (issue(installed, records) for _ in range(3))
    IssuedRequestId.objects.filter(pk=expired).update(expires_at=timezone.now())
    batch = post(
        attributes(good), attributes(good),
        attributes(expired), attributes(secrets.token_hex(16)),
        attributes(None), attributes(unused, gen_ai__prompt="CANARY-PROMPT"),
        attributes(unused.upper()),
        attributes(unused) + [(f"n{i}", 1) for i in range(64)],
    )
    assert deliver(records, batch)[0] == 200
    assert deliver(records, batch)[0] == 200
    assert [r.pk for r in RequestRecord.objects.all()] == [good]
    expected = {
        "received": 1, "sent_again": 3, "expired_id": 2, "unknown_id": 2, "no_id": 2,
        "content_field": 2, "malformed": 2, "over_limit": 2,
    }
    assert counted(records) == expected


def test_rr_08_a_repeat_of_a_kept_record_is_sent_again_after_the_id_is_gone(installed, records):
    request_id = issue(installed, records)
    assert deliver(records, post(attributes(request_id)))[0] == 200
    IssuedRequestId.objects.all().delete()
    assert deliver(records, post(attributes(request_id, gen_ai__usage__input_tokens=99)))[0] == 200
    assert RequestRecord.objects.get().input_tokens == 11
    assert counted(records) == {"received": 1, "sent_again": 1}


@pytest.mark.parametrize(
    ("offset", "kept"),
    [(None, False), (timedelta(0), True), (timedelta(minutes=-4), True),
     (timedelta(minutes=-6), False), (timedelta(minutes=6), False)],
)
def test_rr_08_a_records_time_is_kept_only_near_the_ids(installed, records, offset, kept):
    request_id = issue(installed, records)
    at = timezone.now() + (offset or timedelta(0))
    nanoseconds = 0 if offset is None else int(at.timestamp() * 1e9)
    before = timezone.now()
    deliver(records, post(attributes(request_id), time=nanoseconds))
    stored = RequestRecord.objects.get().time
    if kept:
        assert abs(stored - at) < timedelta(seconds=1)
    else:
        assert before <= stored <= timezone.now()


def test_rr_08_an_id_that_expires_before_its_record_is_stored_is_refused(
    installed, records, monkeypatch
):
    request_id = issue(installed, records)
    real = timezone.now
    IssuedRequestId.objects.filter(pk=request_id).update(expires_at=real())
    # The first look is from before the expiry; the moment of storing is not.
    times = iter([real() - timedelta(minutes=1)])
    monkeypatch.setattr(
        store, "timezone", SimpleNamespace(now=lambda: next(times, None) or real())
    )
    assert deliver(records, post(attributes(request_id)))[0] == 200
    assert not RequestRecord.objects.exists()
    assert not IssuedRequestId.objects.get(pk=request_id).used
    assert counted(records) == {"expired_id": 1}


def test_rr_08_a_record_never_changes_a_usage_total(installed, records):
    before = list(totals.UsageTotal.objects.values())
    deliver(records, post(attributes(issue(installed, records))))
    assert list(totals.UsageTotal.objects.values()) == before


def test_rr_08_text_from_a_record_reaches_no_table_log_or_answer(installed, records, caplog):
    caplog.set_level(logging.DEBUG)
    ids = [issue(installed, records) for _ in range(3)]
    batch = post(
        attributes(ids[0], agw__ai__original_model="CANARY-MODEL",
                   gen_ai__response__model="CANARY-ANSWER", endpoint="CANARY-HOST",
                   CANARY_NAME="CANARY-VALUE", error="CANARY-ERROR",
                   url__path="/CANARY-PATH", gen_ai__provider__name="CANARY-PROVIDER"),
        attributes(ids[1], gen_ai__completion="CANARY-ANSWER"),
        attributes("CANARY-ID"),
        body="CANARY-LOG-TEXT", trace=b"CANARY-TRACE-ID!",
        extra_resource=[("host.name", "CANARY-RESOURCE")],
    )
    assert deliver(records, batch)[0] == 200
    assert deliver(records, b"CANARY not a post")[0] == 400
    stored = []
    for model in (IssuedRequestId, RequestRecord, RecordCount):
        stored += list(model.objects.values())
    assert "CANARY" not in repr(stored) and "CANARY" not in caplog.text
    assert RequestRecord.objects.get().model_id == "private"


# RR-09 what the receiver refuses


@pytest.mark.parametrize("sent", ["wrong", "short", "long", "missing"])
def test_rr_09_the_credential_is_compared_before_the_body_is_read(records, monkeypatch, sent):
    compared = []
    real = hmac.compare_digest
    monkeypatch.setattr(
        receiver.hmac, "compare_digest",
        lambda a, b: compared.append((a, b)) or real(a, b),
    )
    value = {"wrong": secrets.token_urlsafe(32), "short": records.key[:-1],
             "long": records.key + "x", "missing": None}[sent]
    body = Body(b"x" * 100)
    environ = {"wsgi.input": body, receiver.HEADER: value}
    assert deliver(records, b"x" * 100, **environ)[0] == 403
    assert body.reads == 0
    assert compared == [((value or "").encode(), records.key.encode())]
    assert counted(records) == {"bad_credential": 1}


@pytest.mark.parametrize("state", ["closed", "no reader", "no file", "bad file"])
def test_rr_09_off_is_403_without_reading(records, state):
    if state == "closed":
        records.gate.on = False
    elif state == "no reader":
        records.receiver.read = None
    elif state == "no file":
        records.key_file.unlink()
    else:
        records.key_file.write_text("short")
    body = Body(post(attributes()))
    status, headers = deliver(records, b"", **{"wsgi.input": body})
    assert status == 403 and "Retry-After" not in headers and body.reads == 0
    assert records.counts.pending() == {"off": 1}


def test_rr_09_an_id_from_before_the_gate_closed_is_accepted_when_it_opens(installed, records):
    request_id = issue(installed, records)
    records.gate.on = False
    assert deliver(records, post(attributes(request_id)))[0] == 403
    records.gate.on = True
    assert deliver(records, post(attributes(request_id)))[0] == 200
    assert RequestRecord.objects.count() == 1


@pytest.mark.parametrize(
    ("environ", "status"),
    [
        ({"REQUEST_METHOD": "GET"}, 400),
        ({"CONTENT_LENGTH": None}, 400),
        ({"CONTENT_LENGTH": "-1"}, 400),
        ({"CONTENT_LENGTH": "1e3"}, 400),
        ({"HTTP_TRANSFER_ENCODING": "chunked"}, 400),
        ({"HTTP_CONTENT_ENCODING": "gzip"}, 400),
        ({"CONTENT_TYPE": "application/json"}, 400),
        ({"CONTENT_LENGTH": str(1024 * 1024 + 1)}, 413),
        ({"CONTENT_LENGTH": "100000"}, 400),  # shorter than it says
    ],
)
def test_rr_09_a_bad_post_is_refused_and_not_sent_again(records, environ, status):
    got, headers = deliver(records, post(attributes()), **environ)
    assert got == status and "Retry-After" not in headers


def test_rr_09_too_many_records_is_too_large(records):
    assert deliver(records, post(*[attributes()] * 601))[0] == 413
    assert deliver(records, post(*[attributes()] * 600))[0] == 200
    assert counted(records) == {"too_large": 1, "unknown_id": 600}


def test_rr_09_over_a_rate_is_429_with_retry_after(records):
    now = [50.0]
    records.receiver.rates = receiver.Rates(lambda: now[0])
    body = post(attributes(None))
    for _ in range(20):
        assert deliver(records, body)[0] == 200
    status, headers = deliver(records, body)
    assert status == 429 and headers["Retry-After"] == "2"
    # Another sender has its own count, under the whole one of 50.
    for sender in ("192.0.2.2", "192.0.2.3"):
        results = [deliver(records, body, REMOTE_ADDR=sender)[0] for _ in range(20)]
    assert results.count(200) == 10
    now[0] += 1
    assert deliver(records, body)[0] == 200


def test_rr_09_a_stranger_uses_up_no_place_and_no_rate(records):
    now = [50.0]
    records.receiver.rates = receiver.Rates(lambda: now[0])
    for _ in range(100):
        assert deliver(records, b"", credential="x" * 43)[0] == 403
    assert deliver(records, post(attributes(None)))[0] == 200


def test_rr_09_at_most_two_posts_at_a_time(records):
    records.receiver.places.acquire()
    records.receiver.places.acquire()
    body = Body(post(attributes()))
    status, headers = deliver(records, b"", **{"wsgi.input": body, "CONTENT_LENGTH": "5"})
    assert status == 429 and headers["Retry-After"] == "2" and body.reads == 0


def test_rr_09_one_post_is_decoded_and_stored_at_a_time(records, monkeypatch):
    monkeypatch.setattr(receiver, "ANSWER_SECONDS", 0.1)
    records.receiver.working.acquire()
    status, headers = deliver(records, post(attributes()))
    assert status == 429 and headers["Retry-After"] == "2"


def test_rr_09_storage_that_does_not_answer_is_503_with_retry_after(installed, records, monkeypatch):
    request_id = issue(installed, records)
    monkeypatch.setattr(store, "RECORD_WRITE_SECONDS", 0.2)
    path = connection.settings_dict["NAME"]
    other = sqlite3.connect(path, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        status, headers = deliver(records, post(attributes(request_id)))
    finally:
        other.close()
    assert status == 503 and headers["Retry-After"] == "2"
    assert deliver(records, post(attributes(request_id)))[0] == 200
    assert counted(records) == {"storage_unavailable": 1, "received": 1}


def test_rr_09_an_answer_over_time_is_503_and_the_repeat_completes(installed, records, monkeypatch):
    ids = [issue(installed, records) for _ in range(3)]
    monkeypatch.setattr(store, "RECORDS_IN_A_TRANSACTION", 1)
    body = post(*[attributes(i) for i in ids])
    clock = iter([0.0, 0.0, 100.0])
    with monkeypatch.context() as patched:
        patched.setattr(store, "monotonic", lambda: next(clock))
        patched.setattr(receiver, "monotonic", lambda: 0.0)
        assert deliver(records, body)[0] == 503
    assert RequestRecord.objects.count() == 2
    assert deliver(records, body)[0] == 200
    assert RequestRecord.objects.count() == 3
    assert counted(records) == {"storage_unavailable": 1, "received": 3, "sent_again": 2}


def test_rr_09_records_are_written_at_most_50_in_a_transaction(records, monkeypatch):
    with CaptureQueriesContext(connection) as queries:
        assert deliver(records, post(*[attributes(None)] * 120))[0] == 200
    begins = [q for q in queries if q["sql"].startswith("BEGIN")]
    assert len(begins) == 3


# RR-11 the write's limit, retention and deletion


@pytest.mark.parametrize("lock", ["IMMEDIATE", "EXCLUSIVE-at-commit"])
def test_rr_11_a_held_lock_costs_the_id_not_the_request(installed, records, lock, monkeypatch):
    path = connection.settings_dict["NAME"]
    issue(installed, records)
    other = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    give, took = records.give, []

    def give_beside_a_lock(*args):
        # Taken after the check's own reads, which have SQLite's own wait.
        if lock == "IMMEDIATE":
            other.execute("BEGIN IMMEDIATE")
        else:
            # A reader that stays: the write reaches its commit and waits there.
            other.execute("BEGIN")
            other.execute("SELECT count(*) FROM request_records_issuedrequestid").fetchone()
        started = time.monotonic()
        try:
            return give(*args)
        finally:
            took.append(time.monotonic() - started)

    monkeypatch.setattr(records, "give", give_beside_a_lock)
    try:
        response = entry(installed, records)
        assert response.status_code == 200 and HEADER not in response
        print(f"id write beside a held lock given up after {took[0]:.3f} s")
        assert took[0] < 0.6
        assert records.counts.pending() == {"id_not_stored": 1}
        # The abandoned write stores nothing, though the lock stays held.
        time.sleep(0.5)
    finally:
        other.close()
    time.sleep(0.3)
    assert IssuedRequestId.objects.count() == 1
    monkeypatch.setattr(records, "give", give)
    # The next write that works stores the count.
    assert entry(installed, records).status_code == 200
    assert RecordCount.objects.get(pk="id_not_stored").count == 1
    with connection.cursor() as cursor:
        assert cursor.execute("PRAGMA busy_timeout").fetchone() == (20000,)


def test_rr_11_a_write_that_never_returns_is_given_up_and_rolled_back(installed, records):
    release = threading.Event()

    def write():
        release.wait(5)
        RecordCount.objects.create(name="late", count=1)

    started = time.monotonic()
    assert records.writer.run(write, 0.25) is False
    assert time.monotonic() - started < 1
    release.set()
    time.sleep(0.5)
    assert not RecordCount.objects.exists()


@pytest.mark.parametrize("ends", ["committed", "failed"])
def test_rr_11_counts_of_a_commit_given_up_on_are_kept_once(
    installed, records, monkeypatch, ends
):
    real = store.transaction_within
    finished = threading.Event()

    @contextlib.contextmanager
    def slow_commit(seconds):
        try:
            with real(seconds) as before_commit:
                yield before_commit
                # Past the write's limit and the one more wait for a commit.
                time.sleep(1)
                if ends == "failed":
                    raise OperationalError("the commit failed")
        finally:
            finished.set()

    records.counts.add("received")
    monkeypatch.setattr(store, "transaction_within", slow_commit)
    owner = installed.actor["id"]
    given = store.give_id(records.writer, records.counts, owner, "p", "m")
    assert given is None and not finished.is_set()
    assert finished.wait(5)
    time.sleep(0.3)
    stored = dict(RecordCount.objects.values_list("name", "count"))
    waiting = records.counts.pending()
    if ends == "committed":
        assert stored == {"received": 1} and waiting == {"id_not_stored": 1}
    else:
        assert stored == {} and waiting == {"received": 1, "id_not_stored": 1}


def test_rr_11_expired_ids_are_counted_and_deleted_a_few_at_a_time(installed, records):
    long_ago = timezone.now() - timedelta(hours=3)
    owner = User.objects.get(pk=installed.actor["id"])
    IssuedRequestId.objects.bulk_create([
        IssuedRequestId(
            request_id=f"{i:032x}", user=owner, project_id="p", model_id="m",
            issued_at=long_ago, expires_at=long_ago + timedelta(hours=2), used=i < 5,
        )
        for i in range(30)
    ])
    issue(installed, records)
    assert IssuedRequestId.objects.count() == 11
    issue(installed, records)
    assert IssuedRequestId.objects.count() == 2
    assert counted(records) == {"no_record_by_expiry": 25}


def old_records(owner, number):
    old = totals.retention_cutoff() - timedelta(days=1)
    RequestRecord.objects.bulk_create([
        RequestRecord(request_id=f"{i:032x}", user=owner, project_id="p",
                      model_id="m", time=old, provider="other")
        for i in range(number)
    ])


def test_rr_11_old_records_go_on_writes_and_where_old_totals_go(installed, records):
    owner = User.objects.get(pk=installed.actor["id"])
    old_records(owner, 50)
    request_id = issue(installed, records)
    assert RequestRecord.objects.count() == 30
    deliver(records, post(attributes(request_id)))
    assert RequestRecord.objects.count() == 11
    totals.delete_old_totals()
    assert [r.pk for r in RequestRecord.objects.all()] == [request_id]


def test_rr_11_rows_go_with_their_user(installed, records):
    deliver(records, post(attributes(issue(installed, records))))
    issue(installed, records)
    assert RequestRecord.objects.count() == 1 and IssuedRequestId.objects.count() == 2
    User.objects.get(pk=installed.actor["id"]).delete()
    assert not RequestRecord.objects.exists() and not IssuedRequestId.objects.exists()


# RR-12 the admin's sentence


CLOSED = {"applies": True, "state": "ok", "encrypted": True, "plain_port": "closed"}


@pytest.mark.parametrize(
    ("changes", "link", "expected"),
    [
        ({}, {}, None),
        ({ON: "0"}, {"encrypted": False}, None),
        ({"KEEPLANE_APP_TLS": "0"}, {}, "not_encrypted"),
        ({}, {"encrypted": False}, "not_encrypted"),
        ({}, {"encrypted": None}, None),
        ({"KEEPLANE_APP_TLS_CLOSE_PLAIN": "0"}, {"plain_port": "open"}, "port_open"),
        ({}, {"plain_port": "open"}, "port_open"),
        ({}, {"plain_port": "unknown"}, "not_checked"),
        ({"KUBERNETES_SERVICE_HOST": "10.0.0.1"}, {}, "not_available"),
        ({CREDENTIAL_FILE: ""}, {}, "no_credential"),
        ({"reader": "failed"}, {}, "no_reader"),
        ({}, {"applies": False}, None),
        ({}, {"state": "reading"}, None),
    ],
)
def test_rr_12_one_sentence_says_why(installed, records, changes, link, expected):
    environ = {
        **records.environ, "KEEPLANE_APP_TLS": "1", "KEEPLANE_APP_TLS_CLOSE_PLAIN": "1",
    }
    if changes.get("reader"):
        tls.READER_FAILED.touch()
    environ.update(changes)
    said = notice.sentence(environ, {**CLOSED, **link})
    assert said == (None if expected is None else notice.SENTENCES[expected])


def test_rr_12_a_reader_that_does_not_load_turns_records_off(records, monkeypatch, caplog):
    def fails(environ=None):
        raise ImportError("CANARY")

    monkeypatch.setattr(tls, "record_reader", fails)
    made = tls.Records(records.environ, gate=Switch())
    assert made.read is None and tls.READER_FAILED.exists()
    assert made.give(1, {"project_id": "p", "model_id": "m"}) is None
    assert deliver(made, post(attributes()), credential=records.key)[0] == 403
    assert "CANARY" not in caplog.text


@pytest.mark.parametrize("value", [None, "1"])
def test_rr_12_the_admin_view_has_the_field_only_with_the_setting_on(records, monkeypatch, rf, value):
    monkeypatch.setattr(model_views, "admin", lambda request: (None, None))
    monkeypatch.setattr(model_views, "cached_link_report", lambda *a, **k: {**CLOSED, "encrypted": False})
    if value:
        monkeypatch.setenv(ON, value)
    else:
        monkeypatch.delenv(ON, raising=False)
    from rest_framework.test import APIRequestFactory, force_authenticate

    request = APIRequestFactory().get("/api/gateway-link")
    force_authenticate(request, user=User.objects.create(username="admin-view", role="admin"))
    body = model_views.gateway_link(request).data
    assert body.get("records_off") == (notice.SENTENCES["not_encrypted"] if value else None)
    assert ("records_off" in body) is bool(value)


# RR-14 two receivers at once


def test_rr_14_two_receivers_at_once_store_one_row(installed, records):
    second = tls.Records(records.environ, gate=Switch())
    second.key = records.key
    for _ in range(5):
        request_id = issue(installed, records)
        body = post(attributes(request_id))
        start, results = threading.Barrier(2), []

        def run(made):
            start.wait()
            results.append(deliver(made, body)[0])
            connections.close_all()

        threads = [threading.Thread(target=run, args=(m,)) for m in (records, second)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results == [200, 200]
        assert RequestRecord.objects.filter(pk=request_id).count() == 1
    assert counted(records)["received"] == 5 and counted(records)["sent_again"] == 5


# RR-15 the credential


def test_rr_15_the_credential_is_in_no_log_error_answer_or_environment(installed, records, caplog):
    caplog.set_level(logging.DEBUG)
    request_id = issue(installed, records)
    statuses = [
        deliver(records, post(attributes(request_id)))[0],
        deliver(records, b"noise")[0],
        deliver(records, b"", credential=records.key + "x")[0],
    ]

    def broken(body):
        raise RuntimeError(records.key)

    records.receiver.read = broken
    statuses.append(deliver(records, post(attributes()))[0])
    assert statuses == [200, 400, 403, 500]
    assert records.key not in caplog.text
    assert records.key not in repr(dict(os.environ)) + repr(records.environ)
    assert records.key not in repr(list(RecordCount.objects.values()))
