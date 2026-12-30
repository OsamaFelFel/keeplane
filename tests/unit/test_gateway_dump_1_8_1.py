"""Keeplane's applied-state read-back against a recorded 1.8.1 gateway dump.

The two files are what the pinned gateway served for Keeplane's own generated
configuration: the complete `/config_dump` and the configuration that was
loaded. They hold no key value (keys are shown as `<redacted>`, key hashes
are placeholders).
"""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from integrations.gateway.agentgateway import runtime_config, runtime_readback
from integrations.gateway.agentgateway.applied import applied_fingerprint
from integrations.gateway.agentgateway.runtime_config import RuntimeInstallationUnavailable

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "gateway-dump"
IDS = ("oa-gpt4o", "an-haiku", "cu-mock")
MODELS = {
    name: {"key_choice": "shared", "fingerprint": "fp-" + name} for name in IDS
}
TARGETS = {name: "llm:model:" + name for name in IDS}


def recorded():
    return (
        json.loads((FIXTURES / "dump-1.8.1.json").read_text()),
        json.loads((FIXTURES / "generated-for-1.8.1.json").read_text()),
    )


def rename(value, old, new):
    """The same dump with one field name changed everywhere."""
    if isinstance(value, dict):
        return {(new if key == old else key): rename(row, old, new) for key, row in value.items()}
    if isinstance(value, list):
        return [rename(row, old, new) for row in value]
    return value


def private_route(dump):
    routes = dump["binds"][0]["listeners"]["gateway/default"]["routes"]
    return next(row for row in routes.values() if row["name"] == "keeplane-applied-state")


def test_the_recorded_dump_names_the_key_policy_apiKey_not_aPIKey():
    dump, _ = recorded()
    policies = private_route(dump)["inlinePolicies"]
    assert any("apiKey" in policy for policy in policies)
    assert not any("aPIKey" in policy for policy in policies)
    assert '"aPIKey"' not in json.dumps(dump)


def test_the_recorded_1_8_1_dump_passes_the_read_back():
    dump, generated = recorded()
    assert dump["version"]["version"] == "1.8.1"
    runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)
    assert len(applied_fingerprint(dump)) == 64


@pytest.mark.parametrize("gone", [None, "cu-mock"])
def test_some_of_the_guarded_models_read_back_beside_the_whole_guard(gone):
    """A wait confirms the unchanged models against the guard in place."""
    dump, generated = recorded()
    if gone:
        router = next(
            row["backend"]["llmRouter"]
            for row in dump["backends"]
            if "llmRouter" in row["backend"]
        )
        rows = router["target"]["models"]
        rows[:] = [row for row in rows if row["name"] != gone]
    kept = ("oa-gpt4o", "an-haiku")
    runtime_readback.require_applied_overlay(
        dump,
        generated,
        {name: MODELS[name] for name in kept},
        {name: TARGETS[name] for name in kept},
    )


def test_the_recorded_guard_names_what_it_protects():
    _, generated = recorded()
    assert runtime_config.checked_models(generated) == {
        name: row["fingerprint"] for name, row in MODELS.items()
    }


def test_the_old_field_name_is_not_accepted():
    """Keeplane pins one gateway version; a dump in another shape fails closed."""
    dump, generated = recorded()
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(
            rename(dump, "apiKey", "aPIKey"), generated, MODELS, TARGETS
        )


@pytest.mark.parametrize(
    "change",
    ["mode", "location", "prefix", "remove", "extra-field", "budget-removed"],
)
def test_a_changed_private_route_key_policy_is_refused(change):
    dump, generated = recorded()
    inline = private_route(dump)["inlinePolicies"]
    policy = next(row for row in inline if "apiKey" in row)["apiKey"]
    if change == "mode":
        policy["mode"] = "permissive"
    elif change == "location":
        policy["location"]["header"]["name"] = "x-other"
    elif change == "prefix":
        policy["location"]["header"]["prefix"] = ""
    elif change == "remove":
        inline.remove(next(row for row in inline if "apiKey" in row))
    elif change == "extra-field":
        policy["users"] = ["someone"]
    else:
        inline.remove(next(row for row in inline if "budget" in row))
    with pytest.raises(RuntimeInstallationUnavailable):
        runtime_readback.require_applied_overlay(dump, generated, MODELS, TARGETS)


def test_a_dump_from_the_earlier_gateway_has_another_stored_digest():
    """Why an install is published again after the gateway is upgraded."""
    dump, _ = recorded()
    earlier = rename(deepcopy(dump), "apiKey", "aPIKey")
    earlier["version"]["version"] = "1.6.0"
    assert applied_fingerprint(earlier) != applied_fingerprint(dump)
