"""The relay asks an OpenAI-compatible provider to count a streamed answer.

Cases: tests/unit/prompt-caching-cases.md (PC-46 to PC-48).
"""

import json

import pytest

from components.cli import usage_relay
from components.cli.usage_relay import with_stream_usage
from tests.unit import test_cli_usage as base

GRANT, Gateway, call = base.GRANT, base.Gateway, base.call
gateway = base.gateway
PATH = "/v1/chat/completions"


def body(**extra):
    return json.dumps(
        {"model": "m", "messages": [{"role": "user", "content": "x"}], **extra}
    ).encode()


def test_pc_46_a_streaming_chat_gets_include_usage_when_absent():
    sent = body(stream=True)
    assert json.loads(with_stream_usage(PATH, sent))["stream_options"] == {
        "include_usage": True
    }
    other = body(stream=True, stream_options={"x": 1})
    assert json.loads(with_stream_usage(PATH, other))["stream_options"] == {
        "x": 1,
        "include_usage": True,
    }


@pytest.mark.parametrize(
    "sent,path",
    [
        (body(stream=False), PATH),
        (body(), PATH),
        (body(stream=True, stream_options={"include_usage": False}), PATH),
        (body(stream=True, stream_options=3), PATH),
        (body(stream=True), "/v1/embeddings"),
        (b"not json", PATH),
        (b"[]", PATH),
    ],
)
def test_pc_47_anything_else_is_left_byte_for_byte(sent, path):
    assert with_stream_usage(path, sent) == sent


@pytest.mark.parametrize(
    "kind,added",
    [("openai_compatible", True), ("openai", False), ("anthropic", False), (None, False)],
)
def test_pc_48_the_relay_adds_it_for_openai_compatible_only(gateway, kind, added):
    sent = body(stream=True)
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, provider_kind=kind) as relay:
        assert call(relay.url, body=sent)[0] == 200
    counts = relay.usage()
    seen = Gateway.seen[0]
    assert ("stream_options" in json.loads(seen["body"])) is added
    assert int(seen["headers"]["Content-Length"]) == len(seen["body"])
    assert counts["m"]["requests_without_usage"] == 0


def test_pc_49_a_failing_edit_forwards_the_body_unchanged(gateway, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError

    monkeypatch.setattr(usage_relay, "with_usage_request", broken)
    sent = body(stream=True)
    Gateway.seen.clear()
    with usage_relay.Relay(
        gateway.url, grant=GRANT, provider_kind="openai_compatible"
    ) as relay:
        assert call(relay.url, body=sent)[0] == 200
    assert Gateway.seen[0]["body"] == sent
