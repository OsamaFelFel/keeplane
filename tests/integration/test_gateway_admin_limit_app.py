"""What the server does about the limit on the gateway's admin interface.

Cases GAA-01 to GAA-08 in gateway-admin-limit-app-cases.md.
"""

import json
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from integrations.gateway.agentgateway import admin_limit
from integrations.gateway.agentgateway.strategy import over
from model_registry import connections, views
from model_registry.management.commands import check_gateway_store
from model_registry.registration import ModelManagement
from model_registry.runtime_installation import AdminLimitMissing

from tests.integration.test_model_enroller import (  # noqa: F401
    approve,
    declaration,
    gateway,
    model,
)

VALUES = admin_limit.install_values({})

ROOT = Path(__file__).resolve().parents[2]


def answering(status, body):
    return over(SimpleNamespace(request=lambda path, **options: (status, body)))


def limited():
    return admin_limit.limited_base({}, VALUES)


def test_gaa_01_an_unlisted_address_is_refused_before_any_write():
    management = SimpleNamespace(facade=answering(200, limited()))
    management.unlisted_address = lambda address: ModelManagement.unlisted_address(
        management, address
    )
    for listed in ("http://qwen:8080/v1", "https://anywhere.example/v1", None):
        connections.require_listed(management, listed)
    with pytest.raises(connections.ConnectionRefused) as refused:
        connections.require_listed(management, "http://other:8080/v1")
    assert connections.UNLISTED_ADDRESS in refused.value.args
    # A gateway with no limit, or one that cannot say, refuses nothing here.
    for facade in (answering(200, {}), answering(503, {})):
        management.facade = facade
        connections.require_listed(management, "http://other:8080/v1")


@pytest.mark.parametrize(
    "answer, expected",
    [((200, {}), True), ((200, limited()), False), ((503, {}), False)],
)
def test_gaa_02_a_protected_install_is_told_while_its_gateway_has_no_limit(
    monkeypatch, settings, answer, expected
):
    monkeypatch.setattr(views, "MODEL_GATEWAY", answering(*answer))
    monkeypatch.setenv("GATEWAY_MODE", "managed")
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    assert views.admin_interface_not_limited() is expected
    monkeypatch.setenv("GATEWAY_MODE", "existing")
    assert views.admin_interface_not_limited() is False


def test_gaa_03_a_base_without_the_limit_is_not_enrolled(gateway):  # noqa: F811
    f = gateway
    assert f.enroller.reconcile().state == "enrolled"
    served = (f.directory / "gateway.json").read_bytes(), declaration(f)
    trusted = f.directory / "trusted.json"
    older = dict(f.base)
    del older["frontendPolicies"]
    trusted.write_text(json.dumps(older))
    f.resources.append(model("second"))
    approve("second", f.resources)
    with pytest.raises(AdminLimitMissing, match="differ"):
        f.enroller.reconcile()
    # What was enrolled keeps serving: nothing was withdrawn or written.
    assert ((f.directory / "gateway.json").read_bytes(), declaration(f)) == served


def checked(monkeypatch, status, body):
    monkeypatch.setattr(check_gateway_store, "MODEL_GATEWAY", answering(status, body))
    call_command("check_gateway_store")


def test_gaa_04_the_store_check_names_rows_and_never_their_values(
    monkeypatch, capsys
):
    good = {"kind": "llm.model", "id": "a", "value": {
        "id": "a", "name": "a", "provider": "openAI", "params": {"model": "x"}}}
    bad = {"kind": "llm.model", "id": "b\nc", "value": {
        "id": "b", "name": "b", "provider": "openAI",
        "params": {"model": "x", "baseUrl": "http://secret.example"}}}
    checked(monkeypatch, 200, {"resources": [good]})
    assert "passes the check" in capsys.readouterr().out
    with pytest.raises(CommandError, match="1 stored row would not be accepted"):
        checked(monkeypatch, 200, {"resources": [good, bad]})
    said = capsys.readouterr().err
    assert "llm.model b?c: " in said and "secret" not in said
    # A model already stored on the app's TLS port stops the upgrade too.
    stored = {"kind": "llm.model", "id": "d", "value": {
        "id": "d", "name": "d", "provider": "openAI",
        "params": {"model": "x", "baseUrl": "https://secret.example:3443/v1"}}}
    with pytest.raises(CommandError, match="1 stored row would not be accepted"):
        checked(monkeypatch, 200, {"resources": [good, stored]})
    said = capsys.readouterr().err
    assert "llm.model d: " in said and "no model can use port 3443" in said
    assert "secret" not in said


@pytest.mark.parametrize("status, body", [(503, {}), (403, {}), (200, {"other": 1})])
def test_gaa_05_an_unreadable_store_stops_the_upgrade(monkeypatch, status, body):
    with pytest.raises(CommandError, match="could not be read"):
        checked(monkeypatch, status, body)


@pytest.mark.parametrize("status, body", [(503, {"error": "secret-token"}), (401, {})])
def test_gaa_06_an_unreadable_store_names_both_ways_forward(monkeypatch, status, body):
    with pytest.raises(CommandError) as failed:
        checked(monkeypatch, status, body)
    said = str(failed.value)
    guide = (ROOT / check_gateway_store.GUIDE).read_text()
    for heading in ("A gateway that is cut off",
                    "A gateway that is not answering for another reason"):
        assert f"'{heading}'" in said and f"\n## {heading}\n" in guide
    assert "gateway.storeCheck.enabled=false" in said
    assert "remove only the gateway container" in said
    assert "\n### Docker preview\n" in guide.split(
        "\n## A gateway that is not answering for another reason\n")[1]
    # A fixed sentence: nothing of the gateway's answer, no address, no key.
    assert said == check_gateway_store.UNREADABLE and "://" not in said


@pytest.mark.parametrize(
    "setting, address",
    [
        ("PREVIEW_RUNNER_URLS", "http://secret-host:3443"),
        ("PREVIEW_RUNNER_URLS", "http://secret-host:4000/v1"),
        ("PREVIEW_RUNNER_URLS", "http://127.0.0.1:8080"),
        ("PREVIEW_RUNNER_URLS", "http://someone:secret-word@secret-host:8080"),
        ("KEEPLANE_FIXED_MODEL_URLS", "http://secret-host:15000"),
    ],
)
def test_gaa_08_a_listed_address_the_gateway_would_refuse_stops_the_upgrade(
    monkeypatch, setting, address
):
    monkeypatch.setenv(setting, "http://qwen:8080," + address)
    # Nothing is stored: the listed address alone stops it.
    with pytest.raises(CommandError) as failed:
        checked(monkeypatch, 200, {"resources": []})
    said = str(failed.value)
    assert said.startswith("A listed http model address cannot be used: ")
    assert said.endswith(check_gateway_store.CORRECT_SETTING)
    assert "app.runnerUrls" in said and setting in said
    assert "secret" not in said and address not in said
    assert "\n## Model addresses\n" in (ROOT / check_gateway_store.GUIDE).read_text()


def test_gaa_08_a_good_list_over_an_empty_store_passes(monkeypatch, capsys):
    monkeypatch.setenv("PREVIEW_RUNNER_URLS", "http://qwen:8080,http://runner:8081")
    monkeypatch.setenv("KEEPLANE_FIXED_MODEL_URLS", "http://model:18080/v1")
    checked(monkeypatch, 200, {"resources": []})
    assert "passes the check" in capsys.readouterr().out


def test_gaa_07_the_guides_escaping_of_the_password_file():
    guide = (ROOT / check_gateway_store.GUIDE).read_text()
    (program,) = set(re.findall(r"\| base64 -d \| sed '([^']+)'", guide))
    written = subprocess.run(
        ["sed", program], input="a:b\\c%2F&d\n", capture_output=True,
        text=True, check=True,
    ).stdout  # fmt: skip
    # A "\" before each ":" and "\" and nothing else changed.
    assert written == "a\\:b\\\\c%2F&d\n"
