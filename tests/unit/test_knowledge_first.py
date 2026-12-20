"""Ask the knowledge base first: the turn line, the offered tools and the stop without them.

Every case here is free: a stand-in gateway and a stand-in runtime.
"""

import json
import shutil
import subprocess

import pytest

from components.cli import coding, knowledge_access, opencode_adapter, usage_relay
from tests.unit import test_cli_usage as usage_base
from tests.unit import test_knowledge_serve as served

GRANT, Gateway, call = usage_base.GRANT, usage_base.Gateway, usage_base.call
gateway = usage_base.gateway

PREFIX = knowledge_access.OFFER_PREFIX
KB = [PREFIX + "kb_locate", PREFIX + "kb_uses"]


def chat(*names, shape="openai"):
    rows = [{"type": "function", "function": {"name": n}} if shape == "openai"
            else {"name": n} for n in names]
    body = {"model": "coder", "stream": True, "messages": [{"role": "user", "content": "x"}]}
    if names:
        body["tools"] = rows
    return json.dumps(body).encode()


@pytest.fixture
def knowledge(tmp_path):
    base, index = tmp_path / "kb", tmp_path / "idx"
    shutil.copytree(served.SAMPLE, base)
    shutil.copytree(served.INDEX, index)
    return base, index


def turn(tmp_path, monkeypatch, prompt="Fix it.", **options):
    """One stand-in turn: the text the runtime is given, and its settings."""
    seen = {}

    def version(command, **kw):
        return subprocess.CompletedProcess(command, 0, "opencode v2.0.27\n", "")

    def run(command, **kw):
        seen["input"] = kw["input"]
        seen["env"] = kw["env"]
        return subprocess.CompletedProcess(command, 0, "", "")

    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir(exist_ok=True)
    monkeypatch.setattr(opencode_adapter.subprocess, "run", version)
    monkeypatch.setattr(opencode_adapter, "coding_turn", run)
    result = opencode_adapter.run(str(binary), str(directory), served.GATEWAY, "coder", prompt,
                                  "synthetic-grant", **options)
    return seen, result


# KF-01 With the tools the turn text ends with the one fixed line; without, it is untouched.
def test_kf_01_turn_text_with_and_without_the_tools(tmp_path, monkeypatch, knowledge):
    base, index = knowledge
    seen, _ = turn(tmp_path, monkeypatch, knowledge=base, index=index)
    assert seen["input"] == "Fix it.\n\n" + knowledge_access.ASK_LINE
    assert knowledge_access.ASK_LINE == (
        "Before you search or read files, ask the knowledge base: call "
        "keeplane_kb_locate with the words of this request.")
    assert not knowledge_access.SUBSTITUTION.search(knowledge_access.ASK_LINE)
    for options in ({}, {"knowledge": base}):  # none, or a note with no index: no tools
        seen, _ = turn(tmp_path, monkeypatch, **options)
        assert seen["input"].encode() == b"Fix it."
    seen, _ = turn(tmp_path, monkeypatch, tools={"repo": str(tmp_path), "results": str(tmp_path)})
    assert seen["input"] == "Fix it."  # the cached tools alone are not the knowledge tools


# KF-02 The note starts with the ask-first sentence.
def test_kf_02_note_leads_with_ask_first(tmp_path, monkeypatch, knowledge):
    base, index = knowledge
    seen, _ = turn(tmp_path, monkeypatch, knowledge=base, index=index)
    config = json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"])
    [source] = config["plugins"][0]["options"]["sources"]
    assert source["content"].startswith(knowledge_access.ASK_FIRST)
    assert len(source["content"]) <= 1200


# KF-03 The relay records the names offered by the first tooled request only.
def test_kf_03_relay_records_names_from_the_first_tooled_request(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX) as relay:
        assert relay.offered is None
        assert call(relay.url, body=chat())[0] == 200  # no tools (a title, say): says nothing
        assert relay.offered is None
        assert call(relay.url, body=chat("read", *reversed(KB), "other"))[0] == 200
        assert relay.offered == sorted(KB)
        assert call(relay.url, body=chat("read"))[0] == 200  # a later request does not change it
        assert relay.offered == sorted(KB)
    assert not relay.not_offered


@pytest.mark.parametrize("shape", ["openai", "plain"])
def test_kf_03_both_tool_shapes_are_read(gateway, shape):
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX) as relay:
        assert call(relay.url, body=chat(*KB, shape=shape))[0] == 200
    assert relay.offered == sorted(KB)


def test_kf_03_a_relay_with_no_prefix_records_nothing(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        assert call(relay.url, body=chat("read"))[0] == 200
    assert relay.offered is None


# KF-04 When required and none are offered, the first request is refused and nothing is sent on.
def test_kf_04_required_tools_missing_stops_at_once(gateway):
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX,
                           require_tools=True) as relay:
        status, data = call(relay.url, body=chat("read", "edit"))
        assert status == 409 and b"were not offered" in data
        assert call(relay.url, body=chat(*KB))[0] == 409  # a retry is refused too
    assert Gateway.seen == [] and relay.not_offered and relay.offered == []
    assert relay.usage() == {}


def test_kf_04_required_tools_present_go_on(gateway):
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX,
                           require_tools=True) as relay:
        assert call(relay.url, body=chat(*KB))[0] == 200
        assert call(relay.url, body=chat("read"))[0] == 200
    assert len(Gateway.seen) == 2 and not relay.not_offered


# KF-05 The adapter: nothing to serve and required stops before anything starts.
def test_kf_05_required_without_a_served_base_starts_nothing(tmp_path, monkeypatch):
    with pytest.raises(opencode_adapter.KnowledgeToolsNotOffered, match="not offered"):
        turn(tmp_path, monkeypatch, require_knowledge_tools=True)


def test_kf_05_the_result_carries_the_offered_names(tmp_path, monkeypatch, knowledge):
    base, index = knowledge
    _, result = turn(tmp_path, monkeypatch, knowledge=base, index=index)
    assert result.offered_tools is None  # the stand-in runtime sent no request


# KF-06 The line `keeplane code` prints: names and a count.
def test_kf_06_offered_line():
    assert coding.offered_line(None) == "Knowledge tools offered to the model: 0\n"
    assert coding.offered_line(KB) == (
        "Knowledge tools offered to the model: 2 (" + ", ".join(KB) + ")\n")
