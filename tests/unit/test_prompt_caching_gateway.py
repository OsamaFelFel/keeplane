"""D108: the Docker preview's entry check says whether a request has cache breakpoints."""

import json
from copy import deepcopy

import pytest
from integrations.gateway.agentgateway.runtime_config import (
    PROMPT_CACHE_FIELD,
    PROMPT_CACHE_NEEDLES,
    callback_copies,
    model_backends,
    overlay,
)
from integrations.gateway.agentgateway.runtime_readback import compiled_callback, route_guard

from tests.unit.test_runtime_config import applied

MODELS = {"demo": {"fingerprint": "a" * 64, "key_choice": "none"}}


def generated(**options):
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {
            "models": [],
            "policies": {
                "apiKey": {
                    "mode": "strict",
                    "keys": [{"keyHash": "sha256:" + "a" * 64}],
                }
            },
        },
    }
    return overlay(base, MODELS, model_backends(applied(), ["demo"]), **options)


def route(config):
    return config["binds"][-1]["listeners"][0]["routes"][0]


def entry_body(config):
    return route(config)["policies"]["extAuthz"]["protocol"]["http"]["body"]


def final_body(config):
    return next(
        row["policy"]["extAuthz"]["protocol"]["http"]["body"]
        for row in config["policies"]
        if "extAuthz" in row["policy"]
    )


def cel_text(needle):
    """The text a CEL string literal means: two backslashes are one."""
    return needle.replace("\\\\", "\\")


EXPRESSION = " || ".join(
    'string(request.body).contains("' + needle + '")'
    for needle in (
        "prompt_cache_breakpoint",
        r"\\u004",
        r"\\u005",
        r"\\u006",
        r"\\u007",
    )
)


def test_pc_20_the_check_expression_is_the_one_documented():
    assert PROMPT_CACHE_FIELD == ', "prompt_cache": ' + EXPRESSION
    assert [cel_text(n) for n in PROMPT_CACHE_NEEDLES[1:]] == [
        "\\u004",
        "\\u005",
        "\\u006",
        "\\u007",
    ]


def flagged(body):
    """What the expression computes, over the body text (CEL contains)."""
    return any(cel_text(needle) in body for needle in PROMPT_CACHE_NEEDLES)


def test_pc_20b_a_plain_and_an_escaped_key_are_both_flagged():
    key = "prompt_cache_breakpoint"
    plain = json.dumps({"messages": [{key: {"mode": "explicit"}}]})
    assert flagged(plain)
    for position, char in enumerate(key):
        for form in ("\\u%04x", "\\u%04X"):
            spelled = key[:position] + form % ord(char) + key[position + 1 :]
            body = (
                '{"messages":[{"content":[{"type":"text","text":"x","'
                + spelled
                + '":{}}]}]}'
            )
            # The gateway decodes the key, so it would honour this one...
            assert json.loads(body)["messages"][0]["content"][0][key] == {}
            # ...and so the check must flag it.
            assert flagged(body), spelled
    assert not flagged('{"messages":[{"role":"user","content":"hello"}]}')
    # Ordinary non-ASCII escapes are not flagged.
    assert not flagged(json.dumps({"messages": [{"content": "caf\u00e9 \u4e2d"}]}))


def test_pc_21_the_docker_entry_check_carries_the_field():
    body = entry_body(generated(prompt_cache_check=True))
    assert body == (
        '{"project_id": request.headers["x-keeplane-project-id"], '
        '"model_id": json(request.body).model, "prompt_cache": ' + EXPRESSION + "}"
    )
    # Only the entry check: the final check before the model is unchanged.
    assert "prompt_cache" not in final_body(generated(prompt_cache_check=True))


def test_pc_22_the_field_sits_before_the_optional_messages():
    body = entry_body(generated(prompt_cache_check=True, send_messages=True))
    assert ', "prompt_cache": string(' in body
    assert body.index("prompt_cache") < body.index('"messages"')


def test_pc_23_by_default_and_for_a_named_copy_the_config_is_unchanged():
    plain = generated()
    assert "prompt_cache" not in repr(plain)
    # Kubernetes (frozen): a named copy, no check parameter, same bytes as before.
    named = generated(gateway_copy="keeplane-0")
    assert "prompt_cache" not in repr(named)
    assert named == overlay_without_the_option()


def overlay_without_the_option():
    base = {
        "config": {
            "sensitiveHeaders": [
                "authorization",
                "x-api-key",
                "x-keeplane-gateway-credential",
            ]
        },
        "gateways": {"default": {"port": 4000}},
        "llm": {
            "models": [],
            "policies": {
                "apiKey": {
                    "mode": "strict",
                    "keys": [{"keyHash": "sha256:" + "a" * 64}],
                }
            },
        },
    }
    return overlay(
        base,
        MODELS,
        model_backends(applied(), ["demo"]),
        gateway_copy="keeplane-0",
        prompt_cache_check=False,
    )


def test_pc_24_the_gateway_copy_name_is_still_read_with_the_field():
    config = generated(gateway_copy="keeplane-0", prompt_cache_check=True)
    assert callback_copies(config) == {"keeplane-0"}


def served(config):
    r = route(config)
    entry = compiled_callback(r["policies"]["extAuthz"])
    return (
        entry,
        r["policies"],
        [
            {"extAuthz": entry},
            {"retry": deepcopy(r["policies"]["retry"])},
            {
                "timeout": {
                    "requestTimeout": None,
                    "backendRequestTimeout": "60s",
                    "responseIdleTimeout": None,
                }
            },
        ],
    )


def test_pc_25_readback_accepts_exactly_the_generated_check():
    entry, policies, inline = served(generated(prompt_cache_check=True))
    assert route_guard(inline, entry, policies) == [{"extAuthz": entry}]


@pytest.mark.parametrize("served_with", [True, False])
def test_pc_26_readback_refuses_a_check_that_differs(served_with):
    """A served check with the field when none was written, or without it, is refused."""
    entry, policies, _ = served(generated(prompt_cache_check=not served_with))
    other, _, inline = served(generated(prompt_cache_check=served_with))
    assert entry != other
    with pytest.raises(Exception):
        route_guard(inline, entry, policies)


def test_pc_27_a_changed_expression_is_refused():
    config = generated(prompt_cache_check=True)
    entry, policies, inline = served(config)
    inline[0] = deepcopy(inline[0])
    inline[0]["extAuthz"]["protocol"]["http"]["body"] = entry["protocol"]["http"][
        "body"
    ].replace("contains", "startsWith")
    with pytest.raises(Exception):
        route_guard(inline, entry, policies)
