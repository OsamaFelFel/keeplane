# ruff: noqa: F811
"""A connection's usage reading: the setting, its migration and the read route.

Cases KUR-13 to KUR-22 and KUR-32 in unit/key-usage-reading-cases.md. The provider is not
contacted: the fetch is replaced by a function that reads the connection's key the way
the real one does and counts its calls (the worker itself is tested in
tests/unit/test_key_usage_reading.py).
"""

import json
import threading
import time
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from common import api, cost_source
from django.db import connection as database
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, override_settings
from model_registry import cost_key_usage
from model_registry.models import ProviderConnection
from usage import reading_views

from tests.integration.test_provider_connections import (  # noqa: F401
    ACTOR,
    ADDRESS,
    KEY,
    NEW_KEY,
    add_connection,
    add_model,
    setup,
)

GOOD = {"path": "/key", "usage_field": "data.usage", "limit_field": "data.limit"}
ROUTE = "/api/usage/reading"


def public(setup, **body):
    return add_connection(setup, key=KEY, usage_reading=GOOD, **body)


# KUR-13 The setting is stored, shown and audited without any value.
def test_kur_13_a_connection_is_added_with_a_reading(setup):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    status, body = public(setup)
    assert status == 201 and body["usage_reading"] == GOOD
    assert ProviderConnection.objects.get().usage_reading == GOOD
    assert setup.connections.read(body["id"])[1]["usage_reading"] == GOOD
    assert setup.connections.listing()[1]["connections"][0]["usage_reading"] == GOOD
    texts = list(AuditRecord.objects.values_list("description", flat=True))
    assert any(t.endswith("usage reading: on") for t in texts)
    assert not any("/key" in t or "data.usage" in t or KEY in t for t in texts)


def test_kur_13_off_by_default(setup):
    status, body = add_connection(setup, key=KEY)
    assert status == 201 and body["usage_reading"] is None


# KUR-14 Every refusal, with nothing saved (no key file, no row).
@pytest.mark.parametrize(
    "body,fragment",
    [
        ({"usage_reading": {"path": "//x", "usage_field": "a"}}, "usage reading as a path"),
        ({"usage_reading": {"path": "/k", "usage_field": "a b"}}, "usage reading as a path"),
        ({"usage_reading": "yes"}, "usage reading as a path"),
        ({"usage_reading": GOOD, "key": None}, "needs a connection with a key"),
        ({"usage_reading": GOOD, "key": None, "base_url": "http://qwen:8080/v1"}, "needs a connection with a key"),
        ({"usage_reading": GOOD, "kind": "anthropic"}, "not available for this kind"),
    ],
)
def test_kur_14_a_bad_setting_is_refused(setup, body, fragment):
    status, answer = add_connection(setup, **{"key": KEY, **body})
    assert status == 400 and fragment in answer["error"]
    assert not ProviderConnection.objects.exists()
    assert not list(setup.keys.glob("key-*")) if setup.keys.exists() else True


def test_kur_14_the_old_refusals_are_unchanged(setup):
    assert add_connection(setup, extra=1)[1] == {
        "error": "Send a name, kind, address and optional key"
    }
    assert add_connection(setup, key=KEY, base_url="http://x/v1")[1]["error"] == (
        "A connection with a key must use an https:// address"
    )


# KUR-15 Change: turn on, change, turn off; alone; audited as on or off.
def test_kur_15_the_setting_is_changed_on_its_own(setup):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    _, made = add_connection(setup, key=KEY)
    cid = made["id"]
    status, body = setup.connections.change(cid, {"usage_reading": GOOD})
    assert status == 200 and body["usage_reading"] == GOOD
    other = {"path": "/api/key", "usage_field": "usage"}
    assert setup.connections.change(cid, {"usage_reading": other})[1]["usage_reading"] == other
    assert setup.connections.change(cid, {"usage_reading": None})[1]["usage_reading"] is None
    assert ProviderConnection.objects.get().usage_reading is None
    texts = [
        t
        for t in AuditRecord.objects.values_list("description", flat=True)
        if "usage reading" in t
    ]
    assert len(texts) == 3 and texts[-1].endswith("usage reading: off")
    assert not any("/api/key" in t for t in texts)


@pytest.mark.parametrize(
    "body,fragment",
    [
        ({"usage_reading": GOOD, "base_url": "https://x.test/v1"}, "on its own"),
        ({"usage_reading": GOOD, "key": NEW_KEY}, "on its own"),
        ({"usage_reading": {"path": "/k?x", "usage_field": "a"}}, "usage reading as a path"),
    ],
)
def test_kur_15_refusals_on_change(setup, body, fragment):
    _, made = add_connection(setup, key=KEY)
    status, answer = setup.connections.change(made["id"], body)
    assert status == 400 and fragment in answer["error"]
    assert ProviderConnection.objects.get().usage_reading is None


def test_kur_15_a_keyless_connection_cannot_have_one(setup):
    _, made = add_connection(setup, base_url="http://qwen:8080/v1")
    status, answer = setup.connections.change(made["id"], {"usage_reading": GOOD})
    assert status == 400 and "needs a connection with a key" in answer["error"]


def test_kur_15_old_changes_still_refuse_as_before(setup):
    _, made = add_connection(setup, key=KEY)
    assert setup.connections.change(made["id"], {})[1] == {
        "error": "Send a new address or a replacement key"
    }
    assert setup.connections.change(made["id"], {"key": ""})[0] == 400


# KUR-16 The migration applies and reverses; old rows are untouched.
@pytest.mark.django_db(transaction=True)
def test_kur_16_the_migration_applies_and_reverses():
    before = [("model_registry", "0012_provider_connection")]
    after = [("model_registry", "0013_connection_usage_reading")]
    latest = MigrationExecutor(database).loader.graph.leaf_nodes()
    try:
        executor = MigrationExecutor(database)
        executor.migrate(before)
        old = executor.loader.project_state(before).apps.get_model(
            "model_registry", "ProviderConnection"
        )
        old.objects.create(name="Earlier", kind="openai", base_url="https://a.test/v1")
        assert "usage_reading" not in {f.name for f in old._meta.get_fields()}
        upgraded = MigrationExecutor(database)
        upgraded.migrate(after)
        new = upgraded.loader.project_state(after).apps.get_model(
            "model_registry", "ProviderConnection"
        )
        assert new.objects.get(name="Earlier").usage_reading is None
        back = MigrationExecutor(database)
        back.migrate(before)
        assert "usage_reading" not in {
            f.name
            for f in back.loader.project_state(before)
            .apps.get_model("model_registry", "ProviderConnection")
            ._meta.get_fields()
        }
    finally:
        MigrationExecutor(database).migrate(latest)
    assert ProviderConnection.objects.get(name="Earlier").usage_reading is None


# The route.
@pytest.fixture
def route(setup, monkeypatch):
    stores = setup.stores
    monkeypatch.setattr(api, "IDENTITY", stores.identity)
    setup.keys.mkdir(exist_ok=True)
    setup.keys.chmod(0o700)
    monkeypatch.setenv("PROVIDER_KEY_DIR", str(setup.keys))
    stores.identity.create_user(
        {"username": "plain-dev", "role": "developer", "password": "plain-dev-password-1"}
    )
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(reading_views.time, "monotonic", lambda: clock.now)
    reading_views.reset()
    state = SimpleNamespace(delay=0, calls=[], answer="ok", usage=Decimal("1.5"), limit=Decimal(9))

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

    monkeypatch.setattr(cost_key_usage, "fetch", fetch)
    clients = {}
    with override_settings(ALLOWED_HOSTS=["testserver"]):
        for name, user, password in (
            ("admin", "first-admin", "first-test-password-123"),
            ("developer", "plain-dev", "plain-dev-password-1"),
        ):
            client = Client()
            client.cookies["keeplane_session"] = stores.identity.login(user, password)
            clients[name] = client
        clients["signed_out"] = Client()
        yield SimpleNamespace(
            setup=setup, clock=clock, state=state, **clients
        )
    reading_views.reset()


def ask(client, selector):
    return client.get(ROUTE, {"connection": selector} if selector else {})


# KUR-17 Who may read.
def test_kur_17_only_an_admin_reads(route):
    _, made = public(route.setup)
    assert ask(route.signed_out, made["id"]).status_code == 401
    assert ask(route.developer, made["id"]).status_code == 403
    assert route.state.calls == []
    answer = ask(route.admin, made["id"])
    assert answer.status_code == 200
    for method in ("post", "put", "patch", "delete"):
        assert getattr(route.admin, method)(ROUTE).status_code == 405


# KUR-18 The answer, by id or by name; money as text.
def test_kur_18_the_answer(route):
    _, made = public(route.setup)
    for selector in (made["id"], "OpenRouter"):
        route.clock.now += 10
        answer = ask(route.admin, selector)
        assert answer.status_code == 200
        assert answer.json() == {
            "connection": made["id"],
            "usage_usd": "1.5",
            "limit_usd": "9",
            "taken_at": "2026-12-21T01:00:00+00:00",
        }
    route.state.limit = None
    route.clock.now += 10
    assert ask(route.admin, made["id"]).json()["limit_usd"] is None
    assert set(route.state.calls) == {KEY}  # the shared key file was read


# KUR-19 404 for an unknown connection and for one with no reading: the same answer.
def test_kur_19_unknown_and_unset_look_alike(route):
    _, plain = add_connection(route.setup, key=KEY, name="Plain")
    unknown = ask(route.admin, "00000000-0000-4000-8000-000000000000")
    unnamed = ask(route.admin, "nothing")
    unset = ask(route.admin, plain["id"])
    missing = ask(route.admin, None)
    assert {unknown.status_code, unnamed.status_code, unset.status_code, missing.status_code} == {404}
    assert unknown.content == unnamed.content == unset.content == missing.content
    assert route.state.calls == []


# KUR-20 503 with a fixed message when the provider gave no reading.
@pytest.mark.parametrize("reason", ["unreachable", "not_ok", "too_large", "key_unavailable"])
def test_kur_20_no_reading_is_a_plain_503(route, reason, caplog):
    _, made = public(route.setup)
    route.state.answer = reason
    answer = ask(route.admin, made["id"])
    assert answer.status_code == 503
    assert answer.json() == {"error": "The provider did not give a reading"}
    assert KEY not in answer.content.decode() + caplog.text


# KUR-21 At most one fetch per connection every five seconds.
def test_kur_21_the_window(route):
    _, made = public(route.setup)
    first = ask(route.admin, made["id"]).json()
    route.state.usage = Decimal("2.5")
    route.clock.now += 4.9
    again = ask(route.admin, made["id"])
    assert again.json() == first and len(route.state.calls) == 1
    route.clock.now += 0.2
    later = ask(route.admin, made["id"]).json()
    assert later["usage_usd"] == "2.5" and len(route.state.calls) == 2


def test_kur_21_a_failure_is_held_for_the_window_too(route):
    _, made = public(route.setup)
    route.state.answer = "unreachable"
    assert ask(route.admin, made["id"]).status_code == 503
    route.state.answer = "ok"
    route.clock.now += 2
    assert ask(route.admin, made["id"]).status_code == 503
    assert len(route.state.calls) == 1
    route.clock.now += 4
    assert ask(route.admin, made["id"]).status_code == 200


def test_kur_21_connections_have_windows_of_their_own(route):
    _, one = public(route.setup)
    _, two = public(route.setup, name="Second")
    ask(route.admin, one["id"])
    ask(route.admin, two["id"])
    assert len(route.state.calls) == 2


def test_kur_21_a_changed_setting_is_read_afresh(route):
    _, made = public(route.setup)
    ask(route.admin, made["id"])
    route.setup.connections.change(
        made["id"], {"usage_reading": {"path": "/other", "usage_field": "usage"}}
    )
    ask(route.admin, made["id"])
    assert len(route.state.calls) == 2


# KUR-22 Nothing is stored and no key leaves in an answer.
def test_kur_22_nothing_is_stored(route):
    _, made = public(route.setup)
    before = list(ProviderConnection.objects.values())
    answer = ask(route.admin, made["id"])
    assert list(ProviderConnection.objects.values()) == before
    assert KEY not in answer.content.decode()
    assert "usage_reading" not in json.dumps(answer.json())


# KUR-32 Callers racing at once make one fetch.
def test_kur_32_threads_racing_make_one_fetch(route):
    _, made = public(route.setup)
    record = ProviderConnection.objects.get(pk=made["id"])
    route.state.delay = 0.3
    answers, barrier = [], threading.Barrier(8)

    def go():
        barrier.wait()
        answers.append(reading_views.read(record))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(answers) == 8 and len(route.state.calls) == 1
    assert len({id(found) for found, _ in answers}) == 1
