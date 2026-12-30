"""The generated gateway config and its digests, pinned byte for byte.

GWF cases in tests/unit/gateway-facade-cases.md. The expected values were taken
from the code before the gateway modules moved behind the facade: a change to
one byte of the generated config, or to what a digest computes, fails here.
"""

import hashlib
import json
from copy import deepcopy

from integrations.gateway.agentgateway import runtime_config
from integrations.gateway.agentgateway.runtime_config import overlay
from integrations.gateway.agentgateway.applied import applied_fingerprint
from integrations.gateway.agentgateway.runtime_binding import digest as binding_digest
from integrations.gateway.selection import configured_gateway
from model_registry.installed_runtime import digest

CONFIG_BYTES = "06080604364f5450173b575bdadf7f4b53e9b71711354f1e05c0d06ab2e0364f"
CONFIG_ORDERED_BYTES = (
    "4345eda2fd27200daa3046ee6d1f338f76a91fb253cb76c8c2b2ae78df257dd4"
)
CONFIG_DIGEST = "06080604364f5450173b575bdadf7f4b53e9b71711354f1e05c0d06ab2e0364f"
APPLIED_DIGEST = "cedb1095ca06bfa6d42490c9ec4591a59d297fd1e9ea0bcbdc3807ec6a11123c"
# The same dump without its router, as this pin held it before the start times
# were left out: nothing moved for input that has none.
APPLIED_DIGEST_WITHOUT_ROUTER = (
    "a2cc502cdd25d04b14df66603ef17fabed7606d6989d22c18c513862d1787007"
)

MODELS = {
    "shared-model": {"fingerprint": "a" * 64, "key_choice": "shared"},
    "local-model": {"fingerprint": "b" * 64, "key_choice": "none"},
    "own-openai": {"fingerprint": "c" * 64, "key_choice": "personal"},
    "own-anthropic": {"fingerprint": "d" * 64, "key_choice": "personal"},
}
BASE = {
    "config": {
        "sensitiveHeaders": [
            "authorization",
            "cookie",
            "x-api-key",
            "x-keeplane-gateway-credential",
        ]
    },
    "gateways": {"default": {"port": 4000}},
    "ui": {"gateways": "default"},
    "llm": {
        "models": [{"name": "file-owned"}],
        "policies": {
            "apiKey": {"mode": "strict", "keys": [{"keyHash": "sha256:" + "e" * 64}]}
        },
    },
}
OPTIONS = {
    "callback_host": "app:3000",
    "personal_providers": {"own-openai": "openAI", "own-anthropic": "anthropic"},
    "send_messages": True,
    "gateway_copy": "gateway-0",
    "prompt_cache_check": True,
    "session_routed": {"local-model"},
}
APPLIED = {
    "workloads": [],
    "services": [],
    "binds": [{"key": "bind/4000"}],
    "routes": {},
    "policies": [],
    "models": [],
    "version": {"version": "fixture"},
    "config": {},
    "backends": [
        {
            "backend": {
                "ai": {
                    "target": {
                        "providers": [
                            {
                                "active": {
                                    "local-model": {
                                        "capacity": 1,
                                        "info": {
                                            "health": 0.5,
                                            "requestLatency": 1,
                                            "pendingRequests": 2,
                                            "totalRequests": 3,
                                            "consecutiveFailures": 4,
                                            "timesEjected": 0,
                                        },
                                    }
                                },
                                "rejected": {},
                            }
                        ]
                    }
                }
            }
        },
        {
            "backend": {
                "llmRouter": {
                    "name": "llm:router",
                    "target": {
                        "models": [{"name": "local-model", "created": 1797840621}],
                        "virtualModels": [{"name": "any-model", "created": 1797840621}],
                    },
                }
            }
        },
    ],
}


def generated():
    targets = {model_id: "llm:model:" + model_id for model_id in MODELS}
    return overlay(deepcopy(BASE), MODELS, targets, **OPTIONS)


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def values():
    config = generated()
    return (
        # The bytes the enroller writes to the gateway's config file.
        sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":"), allow_nan=False)
        ),
        # The order the generator builds it in, too.
        sha256(json.dumps(config)),
        digest(config),
        applied_fingerprint(deepcopy(APPLIED)),
    )


def test_gwf_01_the_generated_config_and_digests_are_byte_identical():
    assert values() == (
        CONFIG_BYTES,
        CONFIG_ORDERED_BYTES,
        CONFIG_DIGEST,
        APPLIED_DIGEST,
    )
    assert binding_digest(generated()) == CONFIG_DIGEST


def test_gwf_01_a_dump_without_start_times_digests_as_before():
    dump = deepcopy(APPLIED)
    del dump["backends"][1]
    assert applied_fingerprint(dump) == APPLIED_DIGEST_WITHOUT_ROUTER


def test_gwf_01_the_facade_generates_the_same_bytes():
    targets = {model_id: "llm:model:" + model_id for model_id in MODELS}
    config = configured_gateway({}).guarded_config(
        deepcopy(BASE), MODELS, targets, **OPTIONS
    )
    assert sha256(json.dumps(config)) == CONFIG_ORDERED_BYTES


def test_a_guard_with_every_option_names_each_model_it_protects():
    targets = {model_id: "llm:model:" + model_id for model_id in MODELS}
    guard = runtime_config.overlay(deepcopy(BASE), MODELS, targets, **OPTIONS)
    expected = {model_id: row["fingerprint"] for model_id, row in MODELS.items()}
    assert runtime_config.checked_models(guard) == expected
    checks = [
        row for row in guard["policies"]
        if row["name"]["name"].startswith("keeplane-auth-")
    ]
    guard["policies"].append(checks[0])
    assert runtime_config.checked_models(guard) is None
    guard["policies"].pop()
    checks[0]["policy"]["extAuthz"]["protocol"]["http"]["body"] = "null"
    assert runtime_config.checked_models(guard) is None
