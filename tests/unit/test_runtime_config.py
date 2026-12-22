"""Use actual applied native model references without changing raw resources."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from integrations.gateway.agentgateway.runtime_config import (
    SENSITIVE_HEADERS,
    RuntimeInstallationUnavailable,
    model_backends,
    overlay,
)


def applied():
    # Pinned standalone config_dump keeps routes inside the router backend,
    # not its top-level models array. A name-only model has an indexed target.
    return {
        "models": [],
        "backends": [
            {
                "backend": {
                    "llmRouter": {
                        "name": "llm:router",
                        "namespace": "",
                        "target": {
                            "models": [
                                {
                                    "name": "demo",
                                    "created": 1797840621,
                                    "backend": {"backend": "/llm:model:demo"},
                                    "headerMatches": [],
                                }
                            ],
                            "virtualModels": [],
                        },
                    }
                }
            }
        ],
    }


def test_stable_models_keep_raw_configuration_and_existing_operator_auth():
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "ui": {"gateways": "default"},
        "llm": {"models": [{"name": "customer-owned"}]},
    }
    base["llm"]["policies"] = {
        "apiKey": {"mode": "strict", "keys": [{"keyHash": "sha256:" + "a" * 64}]},
    }
    original = deepcopy(base)
    targets = model_backends(applied(), ["demo"])
    assert targets == {"demo": "llm:model:demo"}
    result = overlay(
        base, {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}}, targets
    )
    assert base == original and result["llm"] == base["llm"]
    assert result["ui"] == base["ui"]
    assert result["gateways"]["default"]["port"] == 4000
    assert {
        row["target"]["backend"]["backend"]["name"] for row in result["policies"]
    } == {"llm:model:demo"}


def checks(send_messages=None):
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "x"}]}}},
    }
    options = {} if send_messages is None else {"send_messages": send_messages}
    result = overlay(
        base,
        {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}},
        model_backends(applied(), ["demo"]),
        **options,
    )
    route = result["binds"][-1]["listeners"][0]["routes"][0]
    entry = route["policies"]["extAuthz"]["protocol"]["http"]["body"]
    selected = next(
        row["policy"]["extAuthz"]["protocol"]["http"]["body"]
        for row in result["policies"]
        if "extAuthz" in row["policy"]
    )
    return entry, selected


def test_pd_11_by_default_checks_carry_metadata_only_as_before():
    """Spec 005 ST20: an install not set up for detection sends what main sent."""
    entry, selected = checks()
    assert checks(False) == (entry, selected)
    assert entry == (
        '{"project_id": request.headers["x-keeplane-project-id"], '
        '"model_id": json(request.body).model}'
    )
    assert "messages" not in selected and "size(" not in selected


def test_pd_11_an_install_set_up_for_detection_sends_guarded_messages():
    entry, selected = checks(True)
    messages = (
        '"messages": size(request.body) <= 1048576 '
        "? json(request.body).messages : null"
    )
    assert entry.endswith(", " + messages + "}")
    protected, operator = selected.split(' : request.headers["x-keeplane-installed-runtime"]', 1)
    assert messages in protected
    assert "messages" not in operator


@pytest.mark.parametrize(
    "fault",
    ["missing", "virtual", "duplicate", "conditional", "different-id", "indexed"],
)
def test_ambiguous_or_nonconcrete_applied_routes_are_not_installed(fault):
    dump = applied()
    rows = dump["backends"][0]["backend"]["llmRouter"]["target"]["models"]
    if fault == "missing":
        rows.clear()
    elif fault == "virtual":
        rows[0]["backend"]["backend"] = "/llm:virtual-model:demo:0"
    elif fault == "duplicate":
        rows.append(deepcopy(rows[0]))
    elif fault == "conditional":
        rows[0]["headerMatches"] = [{"name": "untrusted"}]
    elif fault == "indexed":
        rows[0]["backend"]["backend"] = "/llm:model:demo:3"
    else:
        rows[0]["id"] = "different"
    with pytest.raises(RuntimeInstallationUnavailable):
        model_backends(dump, ["demo"])


def test_an_existing_listener_is_not_overwritten():
    with pytest.raises(RuntimeInstallationUnavailable, match="already configured"):
        overlay(
            {
                "config": {"sensitiveHeaders": list(SENSITIVE_HEADERS)},
                "gateways": {"default": {"port": 4000}},
                "binds": [{"port": 5000}],
                "llm": {
                    "policies": {
                        "apiKey": {
                            "mode": "strict",
                            "keys": [{"keyHash": "sha256:" + "a" * 64}],
                        }
                    }
                },
            },
            {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}},
            {"demo": "llm:model:demo"},
        )


def test_adding_personal_policy_preserves_existing_operator_and_shared_guards():
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "a"}]}}},
    }
    shared = {"demo": {"fingerprint": "b" * 64, "key_choice": "shared"}}
    before = overlay(base, shared, {"demo": "llm:model:demo"})
    after = overlay(
        base,
        {**shared, "personal": {"fingerprint": "a" * 64, "key_choice": "personal"}},
        {"demo": "llm:model:demo", "personal": "llm:model:personal"},
        personal_providers={"personal": "openAI"},
    )
    assert all(policy in after["policies"] for policy in before["policies"])
    assert before["gateways"] == after["gateways"]
    assert before["binds"] == after["binds"] and before["llm"] == after["llm"]
    assert sum("backendAuth" in policy["policy"] for policy in after["policies"]) == 1


@pytest.mark.parametrize(
    "provider,header", [("openAI", "authorization"), ("anthropic", "x-api-key")]
)
def test_personal_provider_auth_location_matches_the_validated_raw_provider(
    provider, header
):
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "a"}]}}},
    }
    result = overlay(
        base,
        {"demo": {"fingerprint": "a" * 64, "key_choice": "personal"}},
        {"demo": "llm:model:demo"},
        personal_providers={"demo": provider},
    )
    exchange = next(
        row["policy"]["backendAuth"]["oauthTokenExchange"]
        for row in result["policies"]
        if "backendAuth" in row["policy"]
    )
    location = exchange.get(
        "authorizationLocation",
        {"header": {"name": "authorization", "prefix": "Bearer "}},
    )
    assert location["header"]["name"] == header
    if provider == "anthropic":
        assert location["header"]["prefix"] == ""
    assert header in result["config"]["sensitiveHeaders"]
    strip = next(
        row["policy"]["transformations"]["request"]["replace"]
        for row in result["policies"]
        if "transformations" in row["policy"]
    )
    assert (
        strip
        == '{"content-type": "application/json", "'
        + header
        + '": request.headers["'
        + header
        + '"]}'
    )


@pytest.mark.parametrize(
    "providers", [None, {}, {"demo": "custom"}, {"other": "anthropic"}]
)
def test_personal_provider_map_cannot_be_inferred_or_mismatched(providers):
    with pytest.raises(RuntimeInstallationUnavailable):
        overlay(
            {},
            {"demo": {"key_choice": "personal"}},
            {"demo": "llm:model:demo"},
            personal_providers=providers,
        )


def strips(result):
    return [
        row["policy"]["transformations"]["request"]["replace"]
        for row in result["policies"]
        if "transformations" in row["policy"]
    ]


@pytest.mark.parametrize("key_choice", ["none", "shared"])
def test_a_custom_route_carries_the_session_header_and_cloud_routes_do_not(key_choice):
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "a"}]}}},
    }
    models = {
        "custom": {"fingerprint": "a" * 64, "key_choice": key_choice},
        "cloud": {"fingerprint": "b" * 64, "key_choice": key_choice},
    }
    targets = {"custom": "llm:model:custom", "cloud": "llm:model:cloud"}
    old = strips(overlay(base, models, targets))
    new = strips(overlay(base, models, targets, session_routed={"custom"}))
    # Cloud providers get exactly the old map; the custom route's is conditional
    # on the header being present, so a missing header neither fails nor is empty.
    assert len(old) == len(new) == 2
    changed = [row for row in new if row not in old]
    assert len(changed) == 1
    assert changed[0].startswith('"x-keeplane-session" in request.headers ? {')
    assert 'request.headers["x-keeplane-session"]' in changed[0]
    assert changed[0].endswith(" : " + old[0] if old[0] in changed[0] else " : " + old[1])
    assert sum("x-keeplane-session" in row for row in new) == 1


@pytest.mark.parametrize(
    "listed",
    [
        None,
        "authorization",
        [],
        ["authorization", "x-keeplane-gateway-credential"],
        ["x-api-key", "x-keeplane-gateway-credential"],
        ["authorization", "x-api-key"],
    ],
)
def test_a_base_that_does_not_list_the_sensitive_headers_is_refused(listed):
    base = {
        "config": {} if listed is None else {"sensitiveHeaders": listed},
        "gateways": {"default": {"port": 4000}},
        "llm": {"policies": {"apiKey": {"mode": "strict", "keys": [{"keyHash": "a"}]}}},
    }
    with pytest.raises(RuntimeInstallationUnavailable, match="sensitive headers"):
        overlay(
            base,
            {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}},
            {"demo": "llm:model:demo"},
        )


def test_the_docker_trusted_base_lists_them_and_enrolment_leaves_the_list_alone():
    template = Path(__file__).resolve().parents[2] / "deploy/local/runtime-base.json"
    base = json.loads(template.read_text())
    listed = base["config"]["sensitiveHeaders"]
    assert sorted(listed) == sorted(SENSITIVE_HEADERS)
    result = overlay(
        base,
        {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}},
        {"demo": "llm:model:demo"},
    )
    assert result["config"] == base["config"]
