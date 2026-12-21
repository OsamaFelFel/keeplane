"""Provider connections and a price per model (ADR 035, task 017-03).

Cases PC-01 to PC-20 in provider-connection-cases.md. Connections are added and
changed through the real use cases on the test database, with a synthetic
gateway; key files are written under a temporary directory.
"""

import copy
import json
import logging
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, transaction
from model_registry import connections as connections_module
from model_registry import prices
from model_registry.connections import ConnectionManagement
from model_registry.models import ModelApproval, ProviderConnection
from model_registry.registration import ModelManagement
from model_registry.removal import remove_model_setup
from usage import costs

from tests.unit.test_model_registration_ids import Gateway

KEY = "sk-sentinel-0123456789abcdef"
NEW_KEY = "sk-sentinel-fedcba9876543210"
ADDRESS = "https://openrouter.test/api/v1"
ACTOR = ("1", "first-admin")


class CheckGateway(Gateway):
    """The synthetic gateway, able to refuse a key and to delete a model."""

    def __init__(self, keys_dir):
        super().__init__()
        self.keys_dir = Path(keys_dir)
        self.refuse = set()
        self.refuse_status = 401
        self.answer = {"choices": [{"message": {"content": "OK"}}]}

    def models(self):
        return self.request("/v1/models")

    def delete_model(self, model_id):
        del self.records[model_id]
        return 200, {}

    def request(self, path, body=None, method=None, **options):
        if path == "/v1/chat/completions":
            value = self.records[body["model"]]["value"]
            name = value.get("auth", {}).get("key", {}).get("value", {}).get("file")
            if name and Path(name).name in self.refuse:
                return self.refuse_status, {"error": "provider-said-secret-text"}
            return 200, self.answer
        return super().request(path, body, method, **options)


@pytest.fixture
def setup(domain_services, tmp_path, monkeypatch):
    domain_services.classes.set_enabled(False)
    keys = tmp_path / "keys"

    def save(directory, value):
        path = Path(directory) / ("key-" + uuid.uuid4().hex)
        path.parent.mkdir(exist_ok=True)
        path.write_text(value)
        path.chmod(0o600)
        return str(path)

    monkeypatch.setattr(connections_module, "save_provider_key", save)
    gateway = CheckGateway(keys)

    def build(mode="managed"):
        return ModelManagement(
            domain_services.catalog,
            domain_services.classes,
            gateway,
            ACTOR,
            mode,
            None,
            str(keys),
            {"http://qwen:8080"},
            {"openai": "", "anthropic": ""},
            "",
        )

    registrar = build()
    return SimpleNamespace(
        registrar=registrar,
        build=build,
        connections=ConnectionManagement(registrar),
        gateway=gateway,
        keys=keys,
        stores=domain_services,
    )


def add_connection(setup, **body):
    body = {"name": "OpenRouter", "kind": "openai_compatible", "base_url": ADDRESS, **body}
    return setup.connections.add(body)


def add_model(setup, connection, name, provider_model, **extra):
    return setup.registrar.add(
        {"name": name, "connection": connection, "model": provider_model, **extra}
    )


def key_files(setup):
    return sorted(path.name for path in setup.keys.glob("key-*")) if setup.keys.exists() else []


def test_pc_01_one_connection_serves_many_models_each_with_its_own_definition(setup):
    status, connection = add_connection(setup, key=KEY)
    assert status == 201 and connection["has_key"] and connection["models"] == []
    for name, upstream in (("ergo", "amazon/ergo-1.0"), ("kimi", "moonshot/kimi:free")):
        status, body = add_model(setup, connection["id"], name, upstream)
        assert status == 200, body
    files = key_files(setup)
    assert len(files) == 1
    for name, upstream in (("ergo", "amazon/ergo-1.0"), ("kimi", "moonshot/kimi:free")):
        value = setup.gateway.records[name]["value"]
        assert value["provider"] == {"custom": {"formats": [{"type": "completions"}]}}
        assert value["params"] == {"model": upstream, "baseUrl": ADDRESS}
        assert Path(value["auth"]["key"]["value"]["file"]).name == files[0]
        approval = ModelApproval.objects.get(pk=name)
        assert (approval.origin, approval.provider, approval.key_choice) == (
            "cloud",
            "openai_compatible",
            "shared",
        )
        assert approval.provider_model == upstream
        assert str(approval.connection_id) == connection["id"]
        assert setup.stores.catalog.get(name)["gateway_fingerprint"]
    _, listed = setup.connections.listing()
    assert listed["connections"][0]["models"] == ["ergo", "kimi"]


@pytest.mark.parametrize(
    "kind,provider",
    [("openai", "openAI"), ("anthropic", "anthropic")],
)
def test_pc_02_cloud_kinds_use_their_provider_with_the_connections_address(
    setup, kind, provider
):
    _, connection = add_connection(setup, kind=kind, name="Proxy", key=KEY)
    assert add_model(setup, connection["id"], "gw", "some-model")[0] == 200
    value = setup.gateway.records["gw"]["value"]
    assert value["provider"] == provider
    assert value["params"]["baseUrl"] == ADDRESS
    assert ModelApproval.objects.get(pk="gw").provider == kind


@pytest.mark.parametrize(
    "address",
    [
        "http://openrouter.test/api/v1",
        "https://user:pass@openrouter.test/v1",
        "https://openrouter.test/v1#frag",
        "https://openrouter.test/v1?x=1",
        "https://openrouter.test/v1 ",
        "ftp://openrouter.test/v1",
        "https://",
        "https://host/{env:SECRET}",
    ],
)
def test_pc_03_a_keyed_connection_takes_only_a_clean_https_address(setup, address):
    status, body = add_connection(setup, base_url=address, key=KEY)
    assert status == 400 and KEY not in json.dumps(body)
    assert key_files(setup) == [] and not ProviderConnection.objects.exists()


def test_pc_04_a_keyless_connection_may_use_http_only_for_an_enabled_runner(setup):
    assert add_connection(setup, base_url="http://other:8080/v1")[0] == 400
    status, connection = add_connection(setup, base_url="http://qwen:8080/v1/")
    assert status == 201 and connection["base_url"] == "http://qwen:8080/v1"
    assert not connection["has_key"]
    status, _ = add_model(setup, connection["id"], "own", "qwen3-coder")
    assert status == 200
    value = setup.gateway.records["own"]["value"]
    assert "auth" not in value
    approval = ModelApproval.objects.get(pk="own")
    assert (approval.origin, approval.key_choice) == ("local", "none")


def test_pc_05_a_trailing_slash_is_not_stored(setup):
    _, connection = add_connection(setup, base_url=ADDRESS + "///")
    assert connection["base_url"] == ADDRESS


def test_pc_06_a_customer_run_gateway_refuses_a_keyed_connection(setup):
    existing = setup.build("existing")
    management = ConnectionManagement(existing)
    status, body = management.add(
        {"name": "Keyed", "kind": "openai", "base_url": ADDRESS, "key": KEY}
    )
    assert status == 422 and key_files(setup) == []
    assert not ProviderConnection.objects.exists()
    # A keyed connection that exists anyway cannot take a model there.
    _, connection = add_connection(setup, key=KEY)
    status, body = existing.add(
        {"name": "ergo", "connection": connection["id"], "model": "m"}
    )
    assert status == 422 and setup.gateway.records == {}
    # A keyless one works on a customer-run gateway.
    status, keyless = management.add(
        {"name": "Own", "kind": "openai_compatible", "base_url": "http://qwen:8080/v1"}
    )
    assert status == 201
    assert existing.add({"name": "x", "connection": keyless["id"], "model": "m"})[0] == 200


@pytest.mark.parametrize("name", ["Ergo", "a_b", "a:b", "-a", "", "a" * 64, "a b"])
def test_pc_07_the_model_id_on_a_connection_is_a_slug(setup, name):
    _, connection = add_connection(setup)
    status, _ = add_model(setup, connection["id"], name, "x/y")
    assert status == 400 and setup.gateway.records == {}


@pytest.mark.parametrize("provider_model", ["", "a{env:X}", "a" * 257, "a\nb", " a"])
def test_pc_08_the_provider_model_name_is_plain_text(setup, provider_model):
    _, connection = add_connection(setup)
    assert add_model(setup, connection["id"], "m", provider_model)[0] == 400


def test_pc_09_the_same_provider_model_is_added_once_per_connection(setup):
    _, connection = add_connection(setup)
    assert add_model(setup, connection["id"], "one", "a/b")[0] == 200
    assert add_model(setup, connection["id"], "two", "a/b")[0] == 409
    assert add_model(setup, connection["id"], "one", "c/d")[0] == 409
    _, other = add_connection(setup, name="Second")
    assert add_model(setup, other["id"], "two", "a/b")[0] == 200


def test_pc_10_a_connection_is_not_removed_while_a_model_uses_it(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "one", "a/b")
    add_model(setup, connection["id"], "two", "c/d")
    status, _ = setup.connections.remove(connection["id"])
    assert status == 409 and len(key_files(setup)) == 1
    # Removing one model leaves the key the other still needs.
    status, _ = remove_model_setup(
        "one", ACTOR, setup.stores.catalog, setup.gateway, None, str(setup.keys)
    )
    assert status == 200 and len(key_files(setup)) == 1
    assert setup.registrar.setup("two", {"key_choice": "shared"})[0] == 200
    remove_model_setup(
        "two", ACTOR, setup.stores.catalog, setup.gateway, None, str(setup.keys)
    )
    assert setup.connections.remove(connection["id"])[0] == 200
    assert key_files(setup) == [] and not ProviderConnection.objects.exists()
    assert setup.connections.remove(connection["id"])[0] == 404


def test_pc_11_a_models_own_key_cannot_be_replaced_apart_from_its_connection(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "one", "a/b")
    status, body = setup.registrar.setup(
        "one", {"key_choice": "shared", "replace_shared_key": NEW_KEY}
    )
    assert status == 400 and "connection" in body["error"]
    assert setup.registrar.setup("one", {"key_choice": "none"})[0] == 400


def resources_by_file(setup):
    return {
        name: Path(row["value"]["auth"]["key"]["value"]["file"]).name
        for name, row in setup.gateway.records.items()
    }


def test_pc_12_rotation_points_every_model_at_the_new_key_in_one_step(setup):
    _, connection = add_connection(setup, key=KEY)
    for name, upstream in (("one", "a/b"), ("two", "c/d")):
        add_model(setup, connection["id"], name, upstream)
    old = key_files(setup)[0]
    writes_before = len(setup.gateway.writes)
    status, body = setup.connections.change(connection["id"], {"key": NEW_KEY})
    assert status == 200 and body["models"] == ["one", "two"]
    (new,) = key_files(setup)
    assert new != old
    assert resources_by_file(setup) == {"one": new, "two": new}
    assert not [n for n in setup.gateway.records if n.startswith("keeplane-keycheck-")]
    # The check model, then both models together in one request.
    assert len(setup.gateway.writes) == writes_before + 3
    # Every approval is bound to the model's current gateway definition.
    from model_registry.fingerprints import fingerprint

    raw = setup.gateway.resources()[1]["resources"]
    for name in ("one", "two"):
        assert setup.stores.catalog.get(name)["gateway_fingerprint"] == fingerprint(name, raw)
    assert ProviderConnection.objects.get().key_name == new


def test_pc_13_a_rotation_whose_test_fails_changes_nothing(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "one", "a/b")
    (old,) = key_files(setup)
    before = copy.deepcopy(setup.gateway.records)

    original_save = connections_module.save_provider_key

    def refusing(directory, value):
        path = original_save(directory, value)
        setup.gateway.refuse.add(Path(path).name)
        return path

    connections_module.save_provider_key = refusing
    try:
        status, body = setup.connections.change(connection["id"], {"key": NEW_KEY})
    finally:
        connections_module.save_provider_key = original_save
    assert status == 503 and "Nothing was changed" in body["error"]
    assert key_files(setup) == [old]
    assert setup.gateway.records == before
    assert ProviderConnection.objects.get().key_name == old


def test_pc_14_a_keyed_connections_address_changes_only_with_the_key_again(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "one", "a/b")
    new_address = "https://other.test/v1"
    status, body = setup.connections.change(connection["id"], {"base_url": new_address})
    assert status == 400 and "key again" in body["error"]
    assert setup.gateway.records["one"]["value"]["params"]["baseUrl"] == ADDRESS
    # The new address gets the same checks.
    status, _ = setup.connections.change(
        connection["id"], {"base_url": "http://other.test/v1", "key": NEW_KEY}
    )
    assert status == 400 and len(key_files(setup)) == 1
    status, body = setup.connections.change(
        connection["id"], {"base_url": new_address + "/", "key": NEW_KEY}
    )
    assert status == 200 and body["base_url"] == new_address
    assert setup.gateway.records["one"]["value"]["params"]["baseUrl"] == new_address
    assert len(key_files(setup)) == 1


def test_pc_15_a_keyless_connections_address_change_republishes_its_models(setup):
    _, connection = add_connection(setup, base_url="http://qwen:8080/v1")
    add_model(setup, connection["id"], "one", "a")
    status, _ = setup.connections.change(connection["id"], {"base_url": "https://own.test/v1"})
    assert status == 200
    assert setup.gateway.records["one"]["value"]["params"]["baseUrl"] == "https://own.test/v1"
    assert setup.connections.change(connection["id"], {})[0] == 400
    assert setup.connections.change(connection["id"], {"name": "x"})[0] == 400


def test_pc_16_no_key_appears_in_a_response_a_log_an_audit_record_or_a_gateway_write(
    setup, caplog
):
    caplog.set_level(logging.DEBUG)
    from audit.models import AuditOption

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    seen = []
    status, connection = add_connection(setup, key=KEY)
    seen.append(connection)
    seen.append(add_model(setup, connection["id"], "one", "a/b")[1])
    seen.append(setup.connections.change(connection["id"], {"key": NEW_KEY})[1])
    seen.append(setup.connections.read(connection["id"])[1])
    seen.append(setup.connections.listing()[1])
    seen.append(add_connection(setup, name="Bad", base_url="http://x/v1", key=KEY)[1])
    seen.append(setup.connections.remove(connection["id"])[1])
    blob = json.dumps(seen) + caplog.text + json.dumps(setup.gateway.writes)
    from audit.models import AuditRecord

    blob += " ".join(AuditRecord.objects.values_list("description", flat=True))
    for secret in (KEY, NEW_KEY):
        assert secret not in blob
    for response in seen:
        assert "key_name" not in json.dumps(response) and "fingerprint" not in json.dumps(response)


def test_pc_17_connection_changes_are_audited_without_a_key(setup):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    _, connection = add_connection(setup, key=KEY)
    setup.connections.change(
        connection["id"], {"key": NEW_KEY, "test_model": "a/b"}
    )
    setup.connections.remove(connection["id"])
    texts = list(AuditRecord.objects.values_list("description", flat=True))
    assert any(t.startswith("Added connection OpenRouter") for t in texts)
    assert any("replaced the key" in t for t in texts)
    assert any(t.startswith("Removed connection") for t in texts)
    assert not any(KEY in t or NEW_KEY in t for t in texts)


RATES = {
    "input": "1.5",
    "output": 6,
    "cache_read": "0.15",
    "date": "2026-12-01",
    "source": "https://openrouter.ai/models",
}


def test_pc_18_each_model_is_priced_by_its_own_rates_then_the_list(setup, monkeypatch):
    listed = {
        "version": 1,
        "currency": "USD",
        "date": "2026-10-01",
        "note": "t",
        "prices": [
            {
                "provider": "openai",
                "model": "listed-model",
                "input_per_million": "3",
                "output_per_million": "15",
                "source": "https://developers.openai.com/api/docs/pricing",
                "checked": "2026-10-01",
            }
        ],
    }
    monkeypatch.setattr(prices, "shipped", lambda: prices.parse(listed))
    _, router = add_connection(setup, key=KEY)
    _, cloud = add_connection(setup, name="Proxy", kind="openai", key=KEY)
    add_model(setup, router["id"], "cheap", "a/b", rates=RATES)
    add_model(setup, router["id"], "dear", "c/d", rates={**RATES, "input": "30", "output": "60"})
    add_model(setup, router["id"], "plain", "e/f")
    add_model(setup, cloud["id"], "list-priced", "listed-model")
    add_model(setup, cloud["id"], "own-over-list", "listed-model-2", rates=RATES)
    origins = {
        row["model_id"]: row
        for row in ModelApproval.objects.values(*costs.ORIGIN_FIELDS)
    }
    price = prices.shipped()

    def worked(name):
        status, found = costs.pricing(origins[name], price)
        return status, found and found.cost(1_000_000, 1_000_000)

    assert worked("cheap") == ("estimate", Decimal("7.500000"))
    assert worked("dear") == ("estimate", Decimal("90.000000"))
    assert worked("plain") == ("no_list_price", None)
    assert worked("list-priced") == ("estimate", Decimal("18.000000"))
    assert worked("own-over-list") == ("estimate", Decimal("7.500000"))
    # Even with no usable list, the model's own rates price it.
    assert costs.pricing(origins["cheap"], None)[0] == "estimate"
    stored = ModelApproval.objects.get(pk="cheap")
    assert (stored.rate_cache_read, stored.rate_cache_write) == (Decimal("0.15"), None)
    assert str(stored.rate_date) == "2026-12-01" and stored.rate_source


def test_pc_19_a_keyless_models_own_rates_still_price_it(setup):
    _, own = add_connection(setup, base_url="http://qwen:8080/v1")
    add_model(setup, own["id"], "free", "q", rates=RATES)
    add_model(setup, own["id"], "unpriced", "r")
    origins = {r["model_id"]: r for r in ModelApproval.objects.values(*costs.ORIGIN_FIELDS)}
    assert costs.pricing(origins["free"], None)[0] == "estimate"
    assert costs.pricing(origins["unpriced"], None) == ("local", None)


@pytest.mark.parametrize(
    "rates",
    [
        {"input": "1", "output": "2", "date": "2026-12-01"},
        {"input": "1", "date": "2026-12-01", "source": "s"},
        {"input": "-1", "output": "2", "date": "2026-12-01", "source": "s"},
        {"input": "1.00001", "output": "2", "date": "2026-12-01", "source": "s"},
        {"input": "x", "output": "2", "date": "2026-12-01", "source": "s"},
        {"input": "1", "output": "2", "date": "01/12/2026", "source": "s"},
        {"input": "1", "output": "2", "date": "2026-12-01", "source": "s" * 201},
        {"input": "1", "output": "2", "date": "2026-12-01", "source": "{file:/x}"},
        {"input": "1", "output": "2", "date": "2026-12-01", "source": "s", "extra": 1},
        "free",
    ],
)
def test_pc_20_rates_are_dated_sourced_and_given_together(setup, rates):
    _, connection = add_connection(setup)
    assert add_model(setup, connection["id"], "m", "a/b", rates=rates)[0] == 400
    assert setup.gateway.records == {}


def test_pc_21_the_database_refuses_an_incomplete_connection_model(setup):
    connection = ProviderConnection.objects.create(
        name="C", kind="openai_compatible", base_url=ADDRESS
    )
    base = {
        "provider": "openai_compatible",
        "provider_model": "a/b",
        "connection": connection,
        "origin_recorded_at": "2026-12-01T00:00:00Z",
        "gateway_fingerprint": "f",
    }
    good = [
        {"origin": "cloud", "key_choice": "shared"},
        {"origin": "local", "key_choice": "none"},
    ]
    for index, extra in enumerate(good):
        ModelApproval.objects.create(model_id=f"ok{index}", **base, **extra)
    bad = [
        {"origin": "cloud", "key_choice": "none"},
        {"origin": "local", "key_choice": "shared"},
        {"origin": "cloud", "key_choice": "shared", "provider_model": ""},
        {"origin": "cloud", "key_choice": "shared", "origin_recorded_at": None},
        {"origin": "", "key_choice": "none"},
        {"origin": "cloud", "key_choice": "shared", "provider": "other"},
        {"origin": "local", "key_choice": "none", "connection": None},
    ]
    for index, extra in enumerate(bad):
        with pytest.raises(IntegrityError), transaction.atomic():
            ModelApproval.objects.create(model_id=f"bad{index}", **{**base, **extra})
    with pytest.raises(IntegrityError), transaction.atomic():
        ProviderConnection.objects.create(name="D", kind="nope", base_url=ADDRESS)


def test_pc_22_a_key_is_not_added_to_or_removed_from_a_connection_that_has_models(setup):
    _, keyless = add_connection(setup, base_url="http://qwen:8080/v1")
    add_model(setup, keyless["id"], "own", "q")
    before = copy.deepcopy(setup.gateway.records)
    status, body = setup.connections.change(
        keyless["id"], {"base_url": "https://own.test/v1", "key": KEY}
    )
    assert status == 409 and key_files(setup) == []
    assert setup.gateway.records == before
    assert ProviderConnection.objects.get().key_name == ""
    _, keyed = add_connection(setup, name="Keyed", key=KEY)
    add_model(setup, keyed["id"], "far", "a/b")
    for empty in ({"key": ""}, {"key": None}):
        assert setup.connections.change(keyed["id"], empty)[0] == 400
    assert ProviderConnection.objects.get(name="Keyed").key_name


def test_pc_23_a_keyless_connection_with_no_models_may_take_a_key_after_a_test(setup):
    _, connection = add_connection(setup, base_url="http://qwen:8080/v1")
    status, body = setup.connections.change(
        connection["id"], {"base_url": ADDRESS, "key": KEY}
    )
    assert status == 400 and "test_model" in body["error"] and key_files(setup) == []
    status, body = setup.connections.change(
        connection["id"], {"base_url": ADDRESS, "key": KEY, "test_model": "a/b"}
    )
    assert status == 200 and body["has_key"] and len(key_files(setup)) == 1
    assert not [n for n in setup.gateway.records if n.startswith("keeplane-keycheck-")]


def test_pc_24_the_key_of_a_connection_with_no_models_is_tested_before_it_is_kept(setup):
    _, connection = add_connection(setup, key=KEY)
    (old,) = key_files(setup)
    original_save = connections_module.save_provider_key

    def refusing(directory, value):
        path = original_save(directory, value)
        setup.gateway.refuse.add(Path(path).name)
        return path

    connections_module.save_provider_key = refusing
    try:
        status, _ = setup.connections.change(
            connection["id"], {"key": NEW_KEY, "test_model": "a/b"}
        )
    finally:
        connections_module.save_provider_key = original_save
    assert status == 503 and key_files(setup) == [old]
    assert setup.connections.change(connection["id"], {"key": NEW_KEY})[0] == 400


def test_pc_25_a_connection_models_provider_kind_is_its_connections(setup):
    from model_registry.runtime_views import provider_kind

    for kind, expected in (
        ("openai_compatible", "openai_compatible"),
        ("openai", "openai"),
        ("anthropic", "anthropic"),
    ):
        _, connection = add_connection(setup, name=kind, kind=kind, key=KEY)
        add_model(setup, connection["id"], "m-" + kind.replace("_", "-"), "a/b")
        value = setup.gateway.records["m-" + kind.replace("_", "-")]["value"]
        assert provider_kind(value) == expected


@pytest.fixture
def http(setup, monkeypatch):
    from django.test import Client
    from model_registry import use_cases, views

    stores = setup.stores
    monkeypatch.setattr("common.api.IDENTITY", stores.identity)
    monkeypatch.setattr(use_cases, "CATALOG", stores.catalog)
    monkeypatch.setattr(use_cases, "DATA_CLASSES", stores.classes)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY", setup.gateway)
    monkeypatch.setattr(use_cases, "RUNNER_URLS", {"http://qwen:8080"})
    monkeypatch.setattr(views, "CATALOG", stores.catalog)
    monkeypatch.setattr(views, "MODEL_GATEWAY", setup.gateway)
    monkeypatch.setenv("PROVIDER_KEY_DIR", str(setup.keys))
    admin = Client(HTTP_HOST="127.0.0.1")
    admin.cookies["keeplane_session"] = stores.identity.login(
        "first-admin", "first-test-password-123"
    )
    stores.identity.create_user(
        {"username": "dev-one", "role": "developer", "password": "dev-one-password-1"}
    )
    developer = Client(HTTP_HOST="127.0.0.1")
    developer.cookies["keeplane_session"] = stores.identity.login(
        "dev-one", "dev-one-password-1"
    )
    return SimpleNamespace(admin=admin, developer=developer, anonymous=Client(HTTP_HOST="127.0.0.1"))


ACTION = {"HTTP_X_KEEPLANE_ACTION": "1", "content_type": "application/json"}


def test_pc_26_the_routes_are_for_admins_and_changes_need_the_admin_ui(http, setup):
    for client, status in ((http.anonymous, 401), (http.developer, 403)):
        assert client.get("/api/connections").status_code == status
        assert (
            client.post("/api/connections", json.dumps({}), **ACTION).status_code
            == status
        )
        assert client.get(f"/api/connections/{uuid.uuid4()}").status_code == status
        assert client.delete(f"/api/connections/{uuid.uuid4()}", **ACTION).status_code == status
    body = json.dumps({"name": "OpenRouter", "kind": "openai", "base_url": ADDRESS, "key": KEY})
    # No action header, or a foreign origin: refused before anything is saved.
    assert http.admin.post("/api/connections", body, content_type="application/json").status_code == 403
    assert (
        http.admin.post("/api/connections", body, HTTP_ORIGIN="https://evil.test", **ACTION).status_code
        == 403
    )
    assert key_files(setup) == [] and not ProviderConnection.objects.exists()
    created = http.admin.post("/api/connections", body, **ACTION)
    assert created.status_code == 201 and KEY not in created.content.decode()
    identifier = created.json()["id"]
    assert http.admin.get(f"/api/connections/{identifier}").json()["has_key"] is True
    # PATCH and DELETE need the action header too.
    patch = json.dumps({"key": NEW_KEY, "test_model": "a/b"})
    assert http.admin.patch(f"/api/connections/{identifier}", patch, content_type="application/json").status_code == 403
    assert http.admin.delete(f"/api/connections/{identifier}", "{}", content_type="application/json").status_code == 403
    assert ProviderConnection.objects.count() == 1 and len(key_files(setup)) == 1
    assert http.admin.patch(f"/api/connections/{identifier}", patch, **ACTION).status_code == 200
    assert http.admin.delete(f"/api/connections/{identifier}", "{}", **ACTION).status_code == 200
    assert key_files(setup) == []


def test_pc_27_a_model_with_slash_and_colon_in_its_provider_name_uses_the_slug_in_urls(http, setup):
    created = http.admin.post(
        "/api/connections",
        json.dumps({"name": "OR", "kind": "openai_compatible", "base_url": ADDRESS, "key": KEY}),
        **ACTION,
    ).json()
    added = http.admin.post(
        "/api/models",
        json.dumps({"name": "ergo", "connection": created["id"], "model": "amazon/ergo-1.0:free"}),
        **ACTION,
    )
    assert added.status_code == 200, added.content
    listed = http.admin.get("/api/models").json()["models"]
    entry = next(item for item in listed if item["id"] == "ergo")
    assert entry["upstream_model"] == "amazon/ergo-1.0:free"
    assert entry["connection"]["name"] == "OR" and entry["approved"]
    # Setup and removal routes carry the slug id only.
    assert http.admin.post(
        "/api/models/ergo/setup", json.dumps({"key_choice": "shared"}), **ACTION
    ).status_code == 200
    assert http.admin.post(
        "/api/models",
        json.dumps({"name": "amazon/ergo", "connection": created["id"], "model": "x"}),
        **ACTION,
    ).status_code == 400
    assert http.admin.delete("/api/models/ergo/setup", "{}", **ACTION).status_code == 200
    assert len(key_files(setup)) == 1


def test_pc_28_a_model_added_while_the_key_changes_is_not_approved_on_the_old_key(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "first", "a/b")
    original = setup.registrar.every_copy_reads
    state = {"done": False}

    def rotate_meanwhile(*args, **kwargs):
        if not state["done"]:
            state["done"] = True
            assert setup.connections.change(connection["id"], {"key": NEW_KEY})[0] == 200
        return original(*args, **kwargs)

    setup.registrar.every_copy_reads = rotate_meanwhile
    status, body = add_model(setup, connection["id"], "second", "c/d")
    assert status == 409 and "Nothing was saved" in body["error"]
    assert not ModelApproval.objects.filter(pk="second").exists()
    assert "second" not in setup.gateway.records
    (current,) = key_files(setup)
    assert resources_by_file(setup) == {"first": current}


def test_pc_29_a_key_change_is_undone_when_a_model_was_added_meanwhile(setup):
    _, connection = add_connection(setup, key=KEY)
    add_model(setup, connection["id"], "first", "a/b")
    (old,) = key_files(setup)
    original = setup.registrar.every_copy_reads
    state = {"done": False}

    def add_meanwhile(*args, **kwargs):
        if not state["done"]:
            state["done"] = True
            assert add_model(setup, connection["id"], "second", "c/d")[0] == 200
        return original(*args, **kwargs)

    setup.registrar.every_copy_reads = add_meanwhile
    status, body = setup.connections.change(connection["id"], {"key": NEW_KEY})
    assert status == 503 and "Nothing was changed" in body["error"]
    assert key_files(setup) == [old]
    assert resources_by_file(setup) == {"first": old, "second": old}
    assert ProviderConnection.objects.get().key_name == old
    for name in ("first", "second"):
        assert setup.stores.catalog.get(name)["key_choice"] == "shared"


def test_pc_30_a_reasoning_model_that_spends_its_one_token_thinking_still_answered(setup):
    _, connection = add_connection(setup, key=KEY)
    reasoning = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    setup.gateway.answer = reasoning
    status, body = add_model(setup, connection["id"], "think", "meta/muse-ember-1.1:free")
    assert status == 200, body
    for index, answer in enumerate(
        (
            {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]},
            {"choices": [{"message": {"content": ""}}]},
            {"choices": []},
            {"choices": [{"finish_reason": "length"}]},
            {},
        )
    ):
        setup.gateway.answer = answer
        status, body = add_model(setup, connection["id"], f"bad{index}", f"a/b{index}")
        assert status == 503 and "didn't answer" in body["error"], (answer, body)
        assert f"bad{index}" not in setup.gateway.records


@pytest.mark.parametrize("status", [401, 403])
def test_pc_31_a_refused_key_names_the_connection_and_the_status_and_saves_nothing(
    setup, status
):
    _, connection = add_connection(setup, name="Proxy", key=KEY)
    setup.gateway.refuse_status = status
    setup.gateway.refuse = {Path(name).name for name in key_files(setup)}
    before = (dict(setup.gateway.records), key_files(setup))
    code, body = add_model(setup, connection["id"], "ergo", "vendor/ergo")
    assert code == 503
    assert body == {
        "error": f"Proxy refused the key (status {status}). Nothing was saved."
    }
    assert "provider-said" not in str(body)
    assert (dict(setup.gateway.records), key_files(setup)) == before
