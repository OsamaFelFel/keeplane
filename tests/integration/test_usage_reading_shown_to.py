# ruff: noqa: F811
"""The ``shown_to`` field of a connection's usage reading: validation, default, audit."""

import pytest
from model_registry import cost_key_usage
from model_registry.models import ProviderConnection

from tests.integration.test_provider_connections import (  # noqa: F401
    KEY,
    add_connection,
    setup,
)

GOOD = {"path": "/key", "usage_field": "data.usage", "limit_field": "data.limit"}


def audit_texts():
    from audit.models import AuditRecord

    return list(AuditRecord.objects.values_list("description", flat=True))


@pytest.fixture
def audited(setup):
    from audit.models import AuditOption

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    return setup


@pytest.mark.parametrize("value", ["admins", "runs"])
def test_sh_01_a_good_value_is_stored_and_shown(setup, value):
    status, body = add_connection(setup, key=KEY, usage_reading={**GOOD, "shown_to": value})
    assert status == 201 and body["usage_reading"]["shown_to"] == value
    assert ProviderConnection.objects.get().usage_reading["shown_to"] == value
    assert setup.connections.read(body["id"])[1]["usage_reading"]["shown_to"] == value


@pytest.mark.parametrize("value", ["everyone", "", "Runs", None, 1, True, ["runs"], {"a": 1}])
def test_sh_02_any_other_value_is_refused(setup, value):
    status, answer = add_connection(setup, key=KEY, usage_reading={**GOOD, "shown_to": value})
    assert status == 400 and answer["error"] == "Give shown_to as admins or runs"
    assert not ProviderConnection.objects.exists()
    _, made = add_connection(setup, key=KEY, name="Other")
    status, answer = setup.connections.change(
        made["id"], {"usage_reading": {**GOOD, "shown_to": value}}
    )
    assert status == 400 and answer["error"] == "Give shown_to as admins or runs"
    assert ProviderConnection.objects.get().usage_reading is None


def test_sh_03_a_setting_without_it_reads_as_admins(setup):
    _, body = add_connection(setup, key=KEY, usage_reading=GOOD)
    assert body["usage_reading"] == GOOD
    assert cost_key_usage.shown_to(ProviderConnection.objects.get().usage_reading) == "admins"
    assert cost_key_usage.shown_to({**GOOD, "shown_to": "runs"}) == "runs"
    assert cost_key_usage.shown_to(None) == "admins"
    assert cost_key_usage.shown_to("runs") == "admins"


def test_sh_04_the_other_fields_are_still_checked(setup):
    bad = {"path": "//x", "usage_field": "a", "shown_to": "runs"}
    status, answer = add_connection(setup, key=KEY, usage_reading=bad)
    assert status == 400 and "usage reading as a path" in answer["error"]
    status, _ = add_connection(setup, key=KEY, usage_reading={"shown_to": "runs"})
    assert status == 400


def test_sh_05_the_audit_says_runs_and_nothing_else(audited):
    status, made = add_connection(
        audited, key=KEY, usage_reading={**GOOD, "shown_to": "runs"}
    )
    assert status == 201
    cid = made["id"]
    assert audited.connections.change(cid, {"usage_reading": GOOD})[0] == 200
    assert audited.connections.change(
        cid, {"usage_reading": {**GOOD, "shown_to": "runs"}}
    )[0] == 200
    assert audited.connections.change(cid, {"usage_reading": None})[0] == 200
    texts = [t for t in audit_texts() if "usage reading" in t]
    assert texts[0].endswith("usage reading: on, shown to runs")
    assert texts[1].endswith("usage reading: on")
    assert texts[2].endswith("usage reading: on, shown to runs")
    assert texts[3].endswith("usage reading: off")
    assert not any("/key" in t or "data.usage" in t or KEY in t for t in texts)


def test_sh_06_the_fetch_accepts_a_setting_with_shown_to(monkeypatch):
    from common import cost_source

    started = []

    def popen(*args, **kwargs):
        started.append(True)
        raise OSError

    monkeypatch.setattr(cost_key_usage.subprocess, "Popen", popen)

    class Key:
        def for_provider(self):
            return "k" * 20

    for setting in ({**GOOD, "shown_to": "runs"}, GOOD):
        connection = cost_source.Connection(
            base_url="https://measure.example.test/v1", usage_reading=setting, key=Key
        )
        # Past every check, to the point of starting the worker (which is refused here).
        assert cost_key_usage.fetch(connection) == (None, "unreachable")
    assert len(started) == 2
    assert cost_key_usage.fetch_setting({**GOOD, "shown_to": "runs"}) == GOOD
