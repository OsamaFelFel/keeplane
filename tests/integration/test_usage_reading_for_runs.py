# ruff: noqa: F811
"""``GET /api/runtime/usage/reading``: a run asks for the usage reading of a model's key.

Real Django storage and sign-in; the gateway fakes are the installed runtime tests'. The
provider is never contacted: the fetch is replaced by a function that reads the key the way
the real one does and counts its calls.
"""

import logging
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from common import cost_source
from django.test import Client
from model_registry import cost_key_usage, runtime_views
from model_registry.policy import DjangoModelPolicy
from model_registry.models import ModelApproval, ProviderConnection
from model_registry.resolved_keys import ResolvedProviderKey
from usage import reading_views

from tests.integration.test_installed_runtime import installed  # noqa: F401

pytest_plugins = ("tests.integration.test_installed_runtime",)

KEY = "sk-or-v1-run-reading-key-0001"
NAME = "Measurement Key Connection"
ADDRESS = "https://measure.example.test/v1"
SETTING = {"path": "/key", "usage_field": "data.usage", "limit_field": "data.limit"}
ROUTE = "/api/runtime/usage/reading"
NOT_FOUND = {"error": "No usage reading is available for this model"}


@pytest.fixture
def run(installed, monkeypatch):
    f = installed
    monkeypatch.setattr(runtime_views, "model_policy", lambda: DjangoModelPolicy(f.gateway))
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(reading_views.time, "monotonic", lambda: clock.now)
    reading_views.reset()
    state = SimpleNamespace(
        calls=[], key_reads=[], delay=0, answer="ok", usage=Decimal("1.5"), limit=Decimal(9)
    )

    def read_key(directory, name):
        state.key_reads.append(name)
        return ResolvedProviderKey(KEY)

    def fetch(found, timeout=8):
        assert isinstance(found, cost_source.Connection)
        state.calls.append(found.key().for_provider())
        if state.delay:
            time.sleep(state.delay)
        if state.answer != "ok":
            return None, state.answer
        return (
            cost_source.Reading(
                state.usage, state.limit, datetime(2026, 12, 21, 1, tzinfo=timezone.utc)
            ),
            "ok",
        )

    monkeypatch.setattr(reading_views, "read_private_key", read_key)
    monkeypatch.setattr(cost_key_usage, "fetch", fetch)
    f.clock, f.spy = clock, state
    yield f
    reading_views.reset()


def connect(name=NAME, setting=None, key_name="key-" + "a" * 32, **extra):
    extra.setdefault("key_fingerprint", "f" * 16)
    return ProviderConnection.objects.create(
        name=name,
        kind="openai_compatible",
        base_url=ADDRESS,
        key_name=key_name,
        usage_reading=setting if setting is not None else {**SETTING, "shown_to": "runs"},
        **extra,
    )


def put(model, connection):
    ModelApproval.objects.filter(pk=model).update(connection=connection)


def ask(f, model="private", project=None, token=True, **extra):
    query = {"model": model, "project_id": project or f.project, **extra}
    query = {name: value for name, value in query.items() if value is not None}
    headers = {"HTTP_AUTHORIZATION": "Bearer " + f.token} if token is True else (
        {"HTTP_AUTHORIZATION": "Bearer " + token} if token else {}
    )
    return f.client.get(ROUTE, query, **headers)


def untouched(f):
    return f.spy.calls == [] and f.spy.key_reads == []


def test_rr_01_an_allowed_developer_gets_the_reading(run):
    connection = connect()
    put("private", connection)
    answer = ask(run)
    assert answer.status_code == 200
    body = answer.json()
    assert set(body) == {"key_id", "usage_usd", "limit_usd", "taken_at"}
    assert body["usage_usd"] == "1.5" and body["limit_usd"] == "9"
    assert body["taken_at"] == "2026-12-21T01:00:00+00:00"
    assert len(body["key_id"]) == 16 and int(body["key_id"], 16) >= 0
    assert run.spy.calls == [KEY]
    assert "no-store" in answer["Cache-Control"]


def test_rr_01_no_limit_is_null(run):
    put("private", connect())
    run.spy.limit = None
    assert ask(run).json()["limit_usd"] is None


def test_rr_02_a_model_the_caller_may_not_use_is_404_and_nothing_is_read(run):
    connection = connect()
    put("public", connection)  # approved for another data class only
    put("outside", connection)  # never approved
    for model in ("public", "outside"):
        answer = ask(run, model=model)
        assert answer.status_code == 404 and answer.json() == NOT_FOUND
    assert untouched(run)


def test_rr_02_a_project_the_caller_cannot_open_is_the_same_404(run):
    put("private", connect())
    answer = ask(run, project="00000000-0000-4000-8000-000000000000")
    assert answer.status_code == 404 and answer.json() == NOT_FOUND
    assert ask(run, project="not-a-project").content == answer.content
    assert untouched(run)


def test_rr_03_signed_out_or_a_bad_bearer(run):
    put("private", connect())
    neighbour = run.client.get("/api/runtime/model-price", {"model_id": "private"})
    signed_out = ask(run, token=False)
    bad = ask(run, token="not-a-token")
    assert signed_out.status_code == neighbour.status_code
    bad_neighbour = run.client.get(
        "/api/runtime/model-price", {"model_id": "private"},
        HTTP_AUTHORIZATION="Bearer not-a-token",
    )
    assert bad.status_code == bad_neighbour.status_code
    assert {signed_out.status_code, bad.status_code} <= {401, 403}
    assert untouched(run)


def test_rr_03_an_admin_session_cookie_is_not_a_bearer(run):
    put("private", connect())
    run.stores.identity.create_user(
        {"username": "run-admin", "role": "admin", "password": "run-admin-password-1"}
    )
    admin = Client()
    admin.cookies["keeplane_session"] = run.stores.identity.login(
        "run-admin", "run-admin-password-1"
    )
    answer = admin.get(ROUTE, {"model": "private", "project_id": run.project})
    assert answer.status_code in (401, 403)
    assert untouched(run)


def test_rr_04_shown_to_admins_off_and_unset_are_the_same_404(run):
    connection = connect(setting={**SETTING, "shown_to": "admins"})
    put("private", connection)
    answers = [ask(run)]
    ProviderConnection.objects.filter(pk=connection.pk).update(usage_reading=SETTING)
    answers.append(ask(run))
    ProviderConnection.objects.filter(pk=connection.pk).update(usage_reading=None)
    answers.append(ask(run))
    ProviderConnection.objects.filter(pk=connection.pk).update(
        usage_reading={**SETTING, "shown_to": "runs"}, key_name=""
    )
    answers.append(ask(run))
    assert {a.status_code for a in answers} == {404}
    assert {a.content for a in answers} == {answers[0].content}
    assert answers[0].json() == NOT_FOUND
    assert untouched(run)


def test_rr_05_unknown_model_and_a_model_with_no_connection(run):
    answers = [ask(run, model="no-such-model"), ask(run, model="private")]
    assert {a.status_code for a in answers} == {404}
    assert answers[0].content == answers[1].content
    assert untouched(run)


def test_rr_06_every_404_body_is_the_same_bytes(run):
    connection = connect()
    put("public", connection)
    shown = [
        ask(run, model="public"),
        ask(run, model="outside"),
        ask(run, model="no-such-model"),
        ask(run, model="private"),
        ask(run, project="x"),
    ]
    assert {a.status_code for a in shown} == {404}
    assert len({a.content for a in shown}) == 1
    assert NAME not in shown[0].content.decode() and ADDRESS not in shown[0].content.decode()


@pytest.mark.parametrize(
    "query",
    [
        {"model": "private", "project_id": "P", "x": "1"},
        {"model": "", "project_id": "P"},
        {"model": "a" * 257, "project_id": "P"},
        {"model": "bad\x01id", "project_id": "P"},
        {"model": "private"},
        {"project_id": "P"},
        {},
    ],
)
def test_rr_07_the_request_must_be_one_model_and_one_project(run, query):
    put("private", connect())
    query = {n: run.project if v == "P" else v for n, v in query.items()}
    answer = run.client.get(ROUTE, query, HTTP_AUTHORIZATION="Bearer " + run.token)
    assert answer.status_code == 400
    assert untouched(run)


def test_rr_08_other_methods(run):
    put("private", connect())
    for method in ("post", "put", "patch", "delete"):
        answer = getattr(run.client, method)(
            ROUTE + "?model=private&project_id=" + run.project,
            HTTP_AUTHORIZATION="Bearer " + run.token,
        )
        assert answer.status_code == 405
    assert untouched(run)


@pytest.mark.parametrize("reason", ["unreachable", "not_ok", "too_large", "key_unavailable"])
def test_rr_09_no_reading_is_a_plain_503(run, reason, caplog):
    put("private", connect())
    run.spy.answer = reason
    with caplog.at_level(logging.DEBUG):
        answer = ask(run)
    assert answer.status_code == 503
    assert answer.json() == {"error": "The provider did not give a reading"}
    assert KEY not in answer.content.decode() + caplog.text


def admin_client(f):
    f.stores.identity.create_user(
        {"username": "run-admin", "role": "admin", "password": "run-admin-password-1"}
    )
    client = Client()
    client.cookies["keeplane_session"] = f.stores.identity.login(
        "run-admin", "run-admin-password-1"
    )
    return client


@pytest.fixture
def admin(run, monkeypatch):
    from common import api

    monkeypatch.setattr(api, "IDENTITY", run.stores.identity)
    return admin_client(run)


def test_rr_10_the_window_is_shared_with_the_admin_route(run, admin):
    connection = connect()
    put("private", connection)
    first = ask(run).json()
    assert len(run.spy.calls) == 1
    # The admin route, inside the window, answers the same figure with no new fetch.
    again = admin.get("/api/usage/reading", {"connection": str(connection.pk)})
    assert again.status_code == 200 and again.json()["usage_usd"] == first["usage_usd"]
    assert len(run.spy.calls) == 1
    run.spy.usage = Decimal("2.5")
    run.clock.now += 4.9
    assert ask(run).json() == first
    assert admin.get("/api/usage/reading", {"connection": NAME}).json()["usage_usd"] == "1.5"
    assert len(run.spy.calls) == 1
    run.clock.now += 0.2
    assert ask(run).json()["usage_usd"] == "2.5" and len(run.spy.calls) == 2
    assert admin.get("/api/usage/reading", {"connection": NAME}).json()["usage_usd"] == "2.5"
    assert len(run.spy.calls) == 2


def test_rr_10_the_admin_asks_first_and_the_run_shares_the_answer(run, admin):
    connection = connect()
    put("private", connection)
    assert admin.get("/api/usage/reading", {"connection": str(connection.pk)}).status_code == 200
    assert ask(run).status_code == 200
    assert len(run.spy.calls) == 1


def test_rr_10_a_failed_fetch_counts_toward_the_window(run):
    put("private", connect())
    run.spy.answer = "unreachable"
    assert ask(run).status_code == 503
    run.spy.answer = "ok"
    run.clock.now += 2
    assert ask(run).status_code == 503
    assert len(run.spy.calls) == 1


@pytest.mark.django_db(transaction=True)
def test_rr_10_threads_on_both_routes_make_one_fetch(run, admin):
    connection = connect()
    put("private", connection)
    run.spy.delay = 0.3
    results, barrier = [], threading.Barrier(6)

    def runtime():
        barrier.wait()
        results.append(("runtime", ask(Client_of(run)).status_code))

    def administrator():
        barrier.wait()
        answer = admin.get("/api/usage/reading", {"connection": str(connection.pk)})
        results.append(("admin", answer.status_code))

    threads = [threading.Thread(target=runtime) for _ in range(3)] + [
        threading.Thread(target=administrator) for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert sorted(results) == [("admin", 200)] * 3 + [("runtime", 200)] * 3
    assert len(run.spy.calls) == 1


def Client_of(f):
    clone = SimpleNamespace(**vars(f))
    clone.client = Client()
    return clone


def test_rr_14_a_gateway_outage_does_not_tell_the_setting(run):
    put("private", connect())
    put("public", connect(name="Second", key_name="key-" + "c" * 32))
    plain = ProviderConnection.objects.create(
        name="Plain", kind="openai_compatible", base_url=ADDRESS, key_name="key-" + "d" * 32,
        usage_reading=SETTING,
    )
    put("outside", plain)
    run.state.status = 503  # the gateway cannot be reached
    # A model the caller is not offered (any setting), or none at all: one answer.
    shown = [
        ask(run, model="public"),
        ask(run, model="outside"),
        ask(run, model="no-such-model"),
        ask(run, model="private"),
    ]
    assert len({(a.status_code, a.content) for a in shown}) == 1
    assert shown[0].status_code == 503
    assert untouched(run)
    run.state.status = 200
    assert ask(run, model="private").status_code == 200


def test_rr_11_key_id(run, settings):
    one = connect()
    two = connect(name="Second", key_name="key-" + "b" * 32, key_fingerprint="e" * 16)
    put("private", one)
    put("public", one)
    a = reading_views.key_id(one)
    assert a == reading_views.key_id(one)
    assert a != reading_views.key_id(two)
    assert len(a) == 16 and all(c in "0123456789abcdef" for c in a)
    assert a not in (str(one.pk), one.pk.hex[:16], NAME)
    import hashlib

    for plain in (hashlib.sha256(str(one.pk).encode()), hashlib.sha256(one.pk.bytes),
                  hashlib.md5(str(one.pk).encode()), hashlib.sha1(str(one.pk).encode())):
        assert a != plain.hexdigest()[:16]
    # The same key at another address: the same id; another key: another id.
    ProviderConnection.objects.filter(pk=one.pk).update(base_url="https://other.example.test/v1")
    one.refresh_from_db()
    assert reading_views.key_id(one) == a
    ProviderConnection.objects.filter(pk=one.pk).update(key_fingerprint="d" * 16)
    one.refresh_from_db()
    assert reading_views.key_id(one) != a
    ProviderConnection.objects.filter(pk=one.pk).update(key_fingerprint="f" * 16)
    one.refresh_from_db()
    settings.SECRET_KEY = "another-secret-" + "x" * 40
    assert reading_views.key_id(one) != a


def test_rr_11_two_models_on_one_connection_share_a_key_id(run):
    one = connect()
    put("private", one)
    ModelApproval.objects.filter(pk="public").update(
        approved_classes=["Confidential"], connection=one
    )
    from model_registry.fingerprints import fingerprint

    ModelApproval.objects.filter(pk="public").update(
        gateway_fingerprint=fingerprint("public", run.resources)
    )
    first, second = ask(run, model="private"), ask(run, model="public")
    assert first.status_code == second.status_code == 200
    assert first.json()["key_id"] == second.json()["key_id"]


def test_rr_12_nothing_names_the_connection_the_address_or_the_key(run, caplog):
    connection = connect()
    put("private", connection)
    with caplog.at_level(logging.DEBUG):
        answer = ask(run)
    text = answer.content.decode()
    for secret in (NAME, ADDRESS, KEY, str(connection.pk), "/key", "data.usage", "key-a"):
        assert secret not in text
        assert secret not in caplog.text


def test_rr_12_the_failure_log_holds_only_the_fixed_reason(run, caplog):
    connection = connect()
    put("private", connection)
    run.spy.answer = "unreachable"
    with caplog.at_level(logging.DEBUG):
        answer = ask(run)
    assert answer.status_code == 503
    mine = [r.getMessage() for r in caplog.records if "usage reading" in r.getMessage()]
    assert mine == ["usage reading failed: unreachable"]
    for secret in (NAME, ADDRESS, KEY, str(connection.pk), "/key", "data.usage", "key-a"):
        assert secret not in caplog.text + answer.content.decode()


def test_rr_15_one_model_parameter_only(run):
    put("private", connect())
    answer = run.client.get(
        ROUTE + "?model=private&model=public&project_id=" + run.project,
        HTTP_AUTHORIZATION="Bearer " + run.token,
    )
    assert answer.status_code == 400 and untouched(run)
    answer = run.client.get(
        ROUTE + "?model=private&project_id=" + run.project + "&project_id=" + run.project,
        HTTP_AUTHORIZATION="Bearer " + run.token,
    )
    assert answer.status_code == 400 and untouched(run)


def test_rr_16_a_per_user_access_layer_is_asked_and_obeyed(run, monkeypatch):
    from common import access_layers

    seen = []

    def restrict(context, kind, offered):
        seen.append((dict(context), kind))
        if context.get("user_id") == run.actor["id"]:
            return [m for m in offered if m != "private"], {"private": ""}
        return list(offered), {}

    class Point:
        name = "layer"

        def load(self):
            return restrict

    access_layers.reset()
    monkeypatch.setattr(access_layers, "entry_points", lambda: [Point()])
    try:
        put("private", connect())
        other = run.stores.identity.create_user(
            {"username": "other-dev", "role": "developer", "password": "other-dev-password-1"}
        )
        other_token = run.stores.identity.login("other-dev", "other-dev-password-1")
        denied = ask(run)
        assert denied.status_code == 404 and denied.json() == NOT_FOUND
        assert untouched(run)
        assert (
            {"project_id": run.project, "user_id": run.actor["id"]},
            "models",
        ) in seen
        allowed = ask(run, token=other_token)
        assert allowed.status_code == 200
        assert any(c["user_id"] == other["id"] for c, _ in seen)
        assert len(run.spy.calls) == 1
    finally:
        access_layers.reset()


def test_rr_13_a_change_of_the_setting_is_read_afresh(run):
    connection = connect()
    put("private", connection)
    ask(run)
    ProviderConnection.objects.filter(pk=connection.pk).update(
        usage_reading={"path": "/other", "usage_field": "usage", "shown_to": "runs"}
    )
    ask(run)
    assert len(run.spy.calls) == 2
