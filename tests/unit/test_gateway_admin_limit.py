"""The limit on the gateway's admin interface: the rule, the pins and their checks.

Cases GAL-01 to GAL-10 in gateway-admin-limit-cases.md.
"""

import json
import uuid
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from gateway_publications.factory import envelope
from integrations.gateway.agentgateway import admin_limit, runtime_readback
from integrations.gateway.agentgateway.runtime_config import (
    RuntimeInstallationUnavailable,
)
from integrations.gateway.selection import configured_gateway

from tests.unit.test_gateway_dump_1_8_1 import MODELS, TARGETS, recorded

ROOT = Path(__file__).resolve().parents[2]
VALUES = admin_limit.InstallValues(("http://model:18080/v1",), "/provider-keys")
KEY_FILE = "/provider-keys/key-" + "a" * 32
CUSTOM = {"custom": {"formats": [{"type": "completions"}]}}

# The rule's text for those values. The gateway keeps it byte for byte, so a
# change here is a change to what every install lets its admin key write.
RULE = r'''
request.method == "GET" ||
(request.method == "DELETE" &&
 request.path.startsWith("/api/config/resources/llm.model/"))
|| (request.method == "PUT" &&
    (request.path == "/api/config/resources/llm.model"
       ? json(request.body).resources.map(r, r.value)
       : request.path.startsWith("/api/config/resources/llm.model/")
         ? [json(request.body).value]
         : [false]
    ).all(v,
      v.all(k, k in ["id", "name", "provider", "params", "auth"]) &&
      v.id == v.name &&
      (v.provider == "openAI" || v.provider == "anthropic" ||
       v.provider == {"custom": {"formats": [{"type": "completions"}]}}) &&
      v.params.all(k, k in ["model", "baseUrl"]) &&
      (!has(v.params.baseUrl) ||
       v.params.baseUrl in ["http://model:18080/v1"] ||
       (v.params.baseUrl.matches("^(?i:https)://([A-Za-z0-9._-]+|\\[[0-9A-Fa-f:.]+\\])(:[1-9][0-9]{0,4})?(/[^?# ]*)?$") &&
        !v.params.baseUrl.matches("^(?i:https)://(\\[[^\\]]*\\]|[^/:]*):(4000|5000|15000|15020|15021|3128|3443)(/|$)"))) &&
      (!has(v.auth) ||
       (v.auth.all(k, k == "key") && v.auth.key.all(k, k == "value") &&
        (type(v.auth.key.value) == type("") ||
         (v.auth.key.value.all(k, k == "file") &&
          v.auth.key.value.file.matches("^/provider-keys/key-[0-9a-f]{32}$")))))))
'''.strip("\n")

PINS = {
    "connect": {"mode": "deny"},
    "networkAuthorization": {"rules": [{"allow": "true"}]},
    "http": {},
    "accessLog": {"remove": ["error"]},
}
LOGGING = {"level": "info,agent_llm=error", "database": {"enabled": False}}


def row(**changes):
    value = {
        "id": "demo",
        "name": "demo",
        "provider": "openAI",
        "params": {"model": "fixture"},
    }
    for key, change in changes.items():
        if change is None:
            value.pop(key, None)
        else:
            value[key] = change
    return value


def address(url, provider=CUSTOM):
    return row(provider=provider, params={"model": "fixture", "baseUrl": url})


def test_gal_01_the_rule_and_pins_are_exactly_these():
    assert admin_limit.admin_rule(VALUES) == RULE
    assert admin_limit.PINS == PINS
    base = admin_limit.limited_base({"ui": {"gateways": "default"}}, VALUES)
    assert base["ui"]["policies"]["authorization"] == {"rules": [{"require": RULE}]}
    assert base["frontendPolicies"] == PINS
    assert base["config"]["logging"] == LOGGING
    assert admin_limit.listed_addresses(RULE) == VALUES.http_addresses


def test_gal_02_one_source_gives_the_install_values():
    values = admin_limit.install_values(
        {
            "PREVIEW_RUNNER_URLS": "http://runner:8080/, https://secure:443",
            "KEEPLANE_FIXED_MODEL_URLS": "http://model:18080/v1",
        }
    )
    assert values.http_addresses == (
        "http://model:18080/v1",
        "http://runner:8080",
        "http://runner:8080/v1",
    )
    assert values.key_directory == "/provider-keys"
    default = admin_limit.install_values({})
    assert default.http_addresses == ("http://qwen:8080", "http://qwen:8080/v1")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080",
        "http://127.1:8080",
        "http://2130706433:8080",
        "http://localhost:8080",
        "http://[::1]:8080",
        "http://[::ffff:127.0.0.1]:8080",
        "http://0.0.0.0:8080",
        "http://runner:4000",
        "http://runner:5000",
        "http://runner:15000",
        "http://runner:15020",
        "http://runner:15021",
        "http://runner:3128",
        "http://runner:3443",
        "http://runner:03443/v1",
        "HTTP://RUNNER.:3443",
        "http://run%6eer:3443",
        "http://10.0.0.5:3443",
        "http://[2001:db8::1]:3443/v1",
        "http://[::ffff:10.0.0.5]:3443",
        "http://user@runner:8080",
        "http://runner:8080/?a=1",
    ],
)
def test_gal_03_a_listed_address_that_reaches_the_gateway_is_refused(url):
    with pytest.raises(admin_limit.AdminLimitRefused):
        admin_limit.install_values({"PREVIEW_RUNNER_URLS": url})


@pytest.mark.parametrize(
    "value",
    [
        row(),
        row(provider="anthropic"),
        address("http://model:18080/v1"),
        address("https://host.example:8443/v1"),
        address("HTTPS://[2001:db8::1]/v1"),
        address("https://host.example:3444/v1"),
        address("https://host.example:13443/v1"),
        address("https://host.example/3443"),
        row(auth={"key": {"value": "synthetic"}}),
        row(auth={"key": {"value": {"file": KEY_FILE}}}),
    ],
)
def test_gal_04_keeplane_s_own_model_rows_pass(value):
    assert admin_limit.row_problems(value, VALUES) == []


@pytest.mark.parametrize(
    "value",
    [
        None,
        row(id=None),
        row(id="other"),
        row(provider="bedrock"),
        row(params=None),
        row(params={"model": "fixture", "hostOverride": "127.0.0.1:15000"}),
        row(passthrough={}),
        row(requestHeaders={"remove": ["x"]}),
        address("http://unlisted:8080/v1"),
        address("https://127.0.0.1:15000"),
        address("https://host.example/v1?a=1"),
        address("https://host.example/v1 x"),
        row(auth={}),
        row(auth={"key": {"value": {"file": "/provider-keys/other"}}}),
        row(auth={"key": {"value": {"file": KEY_FILE + "\n"}}}),
    ],
)
def test_gal_05_any_other_row_is_named_without_its_values(value):
    problems = admin_limit.row_problems(value, VALUES)
    assert problems
    said = json.dumps(problems)
    for private in ("unlisted", "host.example", "synthetic", "/provider-keys/other"):
        assert private not in said


# One address on the app's TLS port, in each way of writing a host and a port.
TLS_PORT_ADDRESSES = [
    "https://app:3443",
    "https://app:3443/",
    "https://app:3443/v1",
    "HTTPS://APP.Example:3443/v1",
    "https://app.example.:3443/v1",
    "https://10.0.0.5:3443/v1",
    "https://167772165:3443/v1",
    "https://0x0a000005:3443/v1",
    "https://012.0.0.5:3443/v1",
    "https://10.5:3443/v1",
    "https://[2001:db8::1]:3443/v1",
    "HTTPS://[::FFFF:10.0.0.5]:3443",
    "https://[fd00:0:0:0:0:0:0:5]:3443",
    "https://app:03443/v1",
    "https://app:%33443/v1",
    "https://app:34%343/v1",
    "https://app%2E:3443/v1",
    "https://app%3A3443/v1",
    "http://app:3443/v1",
]


@pytest.mark.parametrize("url", TLS_PORT_ADDRESSES)
def test_gal_10_the_app_s_tls_port_is_refused_on_every_host(url):
    assert admin_limit.APP_TLS_PORT == 3443
    (problem,) = admin_limit.row_problems(address(url), VALUES)
    assert problem.startswith("its address is not https to another port")
    assert "10.0.0.5" not in problem and "example" not in problem.lower()


@pytest.mark.parametrize(
    "url, said",
    [
        ("https://outside.example:3443/v1", True),
        ("http://[2001:db8::1]:03443", True),
        ("https://outside.example:34430/v1?a=1", False),
        ("http://outside.example:8080/v1", False),
    ],
)
def test_gal_10_the_problem_names_the_port_only_for_an_address_on_it(url, said):
    (problem,) = admin_limit.row_problems(address(url), VALUES)
    assert ("no model can use port 3443" in problem) is said


def test_gal_06_only_a_base_with_this_rule_and_these_pins_is_enrolled():
    base = admin_limit.limited_base({}, VALUES)
    admin_limit.require_limited(base, VALUES)
    with pytest.raises(admin_limit.AdminLimitRefused, match="not limited yet"):
        admin_limit.require_limited({}, VALUES)
    other = admin_limit.InstallValues((), VALUES.key_directory)
    with pytest.raises(admin_limit.AdminLimitRefused, match="differ"):
        admin_limit.require_limited(base, other)
    for name in PINS:
        changed = deepcopy(base)
        del changed["frontendPolicies"][name]
        with pytest.raises(admin_limit.AdminLimitRefused, match="differ"):
            admin_limit.require_limited(changed, VALUES)
        conflicting = {"frontendPolicies": {name: {"other": True}}}
        with pytest.raises(admin_limit.AdminLimitRefused, match="already sets"):
            admin_limit.limited_base(conflicting, VALUES)


@pytest.mark.parametrize(
    "name,other",
    [
        ("level", "info"),
        ("level", "debug,agent_llm=error"),
        ("database", {"enabled": True}),
        ("database", {"enabled": False, "url": "sqlite:///data/other.db"}),
    ],
)
def test_gal_11_only_these_logging_settings_are_taken(name, other):
    base = admin_limit.limited_base({}, VALUES)
    for changed in (deepcopy(base), deepcopy(base)):
        changed["config"]["logging"][name] = other
        with pytest.raises(admin_limit.AdminLimitRefused, match="differ"):
            admin_limit.require_limited(changed, VALUES)
        del changed["config"]["logging"][name]
        with pytest.raises(admin_limit.AdminLimitRefused, match="differ"):
            admin_limit.require_limited(changed, VALUES)
    with pytest.raises(admin_limit.AdminLimitRefused, match="already sets"):
        admin_limit.limited_base({"config": {"logging": {name: other}}}, VALUES)


def test_gal_11_other_logging_settings_of_an_install_are_kept():
    base = admin_limit.limited_base(
        {"config": {"logging": {"format": "json"}}}, VALUES
    )
    assert base["config"]["logging"] == {"format": "json", **LOGGING}


@pytest.mark.parametrize(
    "change",
    [
        {"level": ""},
        {"level": "debug"},
        {"database": {"url": "<redacted>", "maxConnections": None}},
        {"level": None},
    ],
)
def test_gal_12_the_read_back_takes_exactly_these_logging_settings(change):
    dump, generated = pinned_dump()
    dump["config"]["logging"].update(change)
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


def test_gal_12_a_running_state_without_the_logging_settings_is_refused():
    dump, generated = pinned_dump()
    del dump["config"]["logging"]
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


def test_gal_12_a_running_state_that_does_not_show_the_database_is_refused():
    dump, generated = pinned_dump()
    del dump["config"]["logging"]["database"]
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


def test_gal_13_the_preview_gateway_file_has_the_same_settings():
    # Read as text: the unit checks install no YAML reader.
    local = (ROOT / "integrations/gateway/local.yaml").read_text()
    (removed,) = PINS["accessLog"]["remove"]
    assert f"\nfrontendPolicies:\n  accessLog:\n    remove: [{removed}]\n" in local
    assert (
        f"\n  logging:\n    level: {LOGGING['level']}\n"
        "    database:\n      enabled: false\n"
    ) in local
    assert LOGGING["database"] == {"enabled": False}


def pinned_dump():
    dump, generated = recorded()
    generated["frontendPolicies"] = deepcopy(PINS)
    rows = runtime_readback.pinned_rows(generated)
    assert sorted(rows) == ["frontend/" + name for name in sorted(PINS)]
    dump["policies"] += deepcopy(list(rows.values()))
    return dump, generated


def test_gal_07_the_read_back_takes_exactly_the_pinned_rows():
    dump, generated = pinned_dump()
    runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


@pytest.mark.parametrize("provider", ["openAI", "anthropic", CUSTOM])
def test_gal_09_the_publish_write_is_outside_the_admin_limit(provider):
    """``gateway_publications`` is not in use; wiring it up needs a wider limit."""
    model = row(provider=provider)
    # publication.py writes {"value": candidate.value}, built by envelope().
    value = envelope(SimpleNamespace(value=model), uuid.UUID(int=1))

    assert admin_limit.row_problems(model, VALUES) == []
    assert set(value) - set(admin_limit.ROW_KEYS) == {
        "authorization",
        "requestHeaders",
    }
    assert admin_limit.row_problems(value, VALUES)


@pytest.mark.parametrize("fault", ["missing", "changed", "unpinned"])
def test_gal_07_another_frontend_row_is_refused(fault):
    dump, generated = pinned_dump()
    if fault == "missing":
        dump["policies"].pop()
    elif fault == "changed":
        dump["policies"][-1]["policy"] = {"frontend": {"connect": {"mode": "route"}}}
    else:
        del generated["frontendPolicies"]
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


def test_gal_08_only_what_is_stored_is_checked():
    gateway = configured_gateway({})
    stored = {"kind": "frontend.policy", "id": "connect", "source": "database"}
    assert gateway.stored_row_problems(stored, environ={})
    assert gateway.stored_row_problems(dict(stored, source="file"), environ={}) == []
    kept = {"kind": "llm.model", "id": "demo", "value": row(), "source": "database"}
    assert gateway.stored_row_problems(kept, environ={}) == []

