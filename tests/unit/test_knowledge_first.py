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


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


# KF-03 The relay records the names offered by the first tooled request it forwards.
def test_kf_03_relay_records_names_from_the_first_forwarded_tooled_request(gateway):
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX) as relay:
        assert relay.offered is None
        assert call(relay.url, body=chat())[0] == 200  # no tools (a title, say): says nothing
        assert relay.offered is None
        assert call(relay.url, body=chat("read", *reversed(KB), "other"))[0] == 200
        assert relay.offered == sorted(KB)
        assert call(relay.url, body=chat("read"))[0] == 200  # a later request is not held back
        assert relay.offered == sorted(KB)
    assert not relay.not_offered and len(Gateway.seen) == 3


@pytest.mark.parametrize("shape", ["openai", "plain"])
def test_kf_03_both_tool_shapes_are_read(gateway, shape):
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX) as relay:
        assert call(relay.url, body=chat(*KB, shape=shape))[0] == 200
    assert relay.offered == sorted(KB)


def test_kf_03_a_relay_with_no_prefix_records_nothing(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT) as relay:
        assert call(relay.url, body=chat("read"))[0] == 200
    assert relay.offered is None


# KF-04 A tooled request without the knowledge tools is held back, then the retry goes on.
@pytest.mark.parametrize("required", [False, True])
def test_kf_04_refused_then_accepted_with_nothing_counted(gateway, required, tmp_path):
    from components.cli import usage_journal

    Gateway.seen.clear()
    journal = usage_journal.Journal.start(tmp_path, "https://k.example", "p", "a")
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, require_tools=required,
                           journal=journal, clock=Clock()) as relay:
        status, data = call(relay.url, body=chat("read", "edit"))
        assert status == 409 and b"were not offered" in data
        assert relay.offered is None and Gateway.seen == [] and relay.pending == {}
        assert call(relay.url, body=chat("read", *KB))[0] == 200  # the retry has them
        assert relay.offered == sorted(KB)
    assert len(Gateway.seen) == 1 and not relay.not_offered and relay.refusals == 1
    rows = relay.usage()
    assert sum(r["requests"] for r in rows.values()) == 1  # the refused one is not counted
    journal.close()


# KF-04 The grace window, with an injected clock.
def test_kf_04_after_the_grace_a_normal_turn_goes_on_and_records_none(gateway):
    Gateway.seen.clear()
    clock = Clock()
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, grace=20,
                           clock=clock) as relay:
        assert call(relay.url, body=chat("read"))[0] == 409
        clock.now += 19.9
        assert call(relay.url, body=chat("read"))[0] == 409
        clock.now += 0.2
        assert call(relay.url, body=chat("read"))[0] == 200  # forwarded, never blocked
        assert relay.offered == [] and relay.not_offered and not relay.stop.is_set()
        assert call(relay.url, body=chat("read"))[0] == 200
    assert len(Gateway.seen) == 2


def test_kf_04_after_the_grace_required_tools_stop_the_turn(gateway):
    Gateway.seen.clear()
    clock = Clock()
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, require_tools=True,
                           grace=20, clock=clock) as relay:
        assert call(relay.url, body=chat("read"))[0] == 409
        assert not relay.stop.is_set()
        clock.now += 20
        assert call(relay.url, body=chat("read"))[0] == 409
        assert relay.stop.is_set() and relay.not_offered
    assert Gateway.seen == []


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


# KF-07 A turn cut off by its time limit while its requests were refused for missing tools
# is a not-offered stop under --require-knowledge-tools, and a timeout otherwise.
@pytest.mark.parametrize("required", [True, False])
def test_kf_07_time_limit_while_refused(tmp_path, monkeypatch, knowledge, required):
    base, index = knowledge

    def refused_then_cut(command, **kw):
        config = json.loads(kw["env"]["OPENCODE_CONFIG_CONTENT"])
        url = config["providers"]["keeplane"]["settings"]["baseURL"]
        assert call(url, body=chat("read"), grant=kw["env"]["KEEPLANE_RUNTIME_GRANT"])[0] == 409
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(opencode_adapter.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(
        c, 0, "opencode v2.0.27\n", ""))
    monkeypatch.setattr(opencode_adapter, "coding_turn", refused_then_cut)
    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir()
    expected = opencode_adapter.KnowledgeToolsNotOffered if required else subprocess.TimeoutExpired
    with pytest.raises(expected):
        opencode_adapter.run(str(binary), str(directory), served.GATEWAY, "coder", "Fix it.",
                             "synthetic-grant", knowledge=base, index=index,
                             require_knowledge_tools=required)


# KF-08 With a cost cap and the knowledge tools together: the order of the checks in `forward`.
CAP_RATES = {"coder": {"new": 1_000_000, "write": 0, "read": 0, "output": 1_000_000}}


def test_kf_08_cap_first_then_held_back_requests_neither_counted_nor_journaled(gateway, tmp_path):
    from components.cli import usage_journal

    Gateway.seen.clear()
    journal = usage_journal.Journal.start(tmp_path, "https://k.example", "p", "a")
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, journal=journal,
                           max_usd="1", rates=CAP_RATES, clock=Clock()) as relay:
        assert call(relay.url, body=chat("read"))[0] == 409  # held back for the tools
        assert Gateway.seen == [] and relay.pending == {}
        assert call(relay.url, body=chat(*KB))[0] == 200  # the retry; it crosses the cap
        deadline = __import__("time").monotonic() + 5
        while not relay.capped.is_set() and __import__("time").monotonic() < deadline:
            __import__("time").sleep(0.01)
        assert relay.capped.is_set()
        # Capped: nothing goes on, whatever the tools; the answer is the cap's (403), not 409.
        for body in (chat(), chat("read"), chat(*KB)):
            assert call(relay.url, body=body)[0] == 403
    assert len(Gateway.seen) == 1
    assert sum(r["requests"] for r in relay.usage().values()) == 1
    journal.close()


# KF-09 A turn that is both capped and refused for tools reports the cap.
@pytest.mark.parametrize("raised", ["cap", "time", "none"])
def test_kf_09_stops_each_raise_their_own_exception(tmp_path, monkeypatch, knowledge, gateway, raised):
    base, index = knowledge

    def stand_in(command, **kw):
        config = json.loads(kw["env"]["OPENCODE_CONFIG_CONTENT"])
        url = config["providers"]["keeplane"]["settings"]["baseURL"]
        token = kw["env"]["KEEPLANE_RUNTIME_GRANT"]
        assert call(url, body=chat("read"), grant=token)[0] == 409  # refused for missing tools
        if raised == "cap":
            raise opencode_adapter.CostCapped(command, 1)
        if raised == "time":
            raise subprocess.TimeoutExpired(command, 1)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(opencode_adapter.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(
        c, 0, "opencode v2.0.27\n", ""))
    monkeypatch.setattr(opencode_adapter, "coding_turn", stand_in)
    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir()
    expected = {"cap": opencode_adapter.CostCapped,
                "time": opencode_adapter.KnowledgeToolsNotOffered,  # the tools were the cause
                "none": None}[raised]
    arguments = (str(binary), str(directory), gateway.url, "coder", "Fix it.", GRANT)
    options = dict(knowledge=base, index=index, require_knowledge_tools=True,
                   max_usd=__import__("decimal").Decimal("5"), rates=CAP_RATES)
    if expected is None:
        # A runtime that ends with the tools still refused: the not-offered stop is
        # raised only once the relay has set its stop (not here), so the result stands.
        assert opencode_adapter.run(*arguments, **options).offered_tools is None
    else:
        with pytest.raises(expected):
            opencode_adapter.run(*arguments, **options)


# KF-10 The runtime is ended by the knowledge-tools stop while the cap's stop is also wired.
def test_kf_10_kill_event_ends_the_runtime_and_is_independent_of_the_cap_stop():
    import sys
    import threading

    kill, stop = threading.Event(), threading.Event()
    threading.Timer(0.3, kill.set).start()
    result = opencode_adapter.coding_turn(
        [sys.executable, "-c", "import time; time.sleep(60)"], input="", env=None, cwd=None,
        timeout=60, kill=kill, stop=stop)
    assert result.returncode != 0 and not stop.is_set()


# KF-11 The two stops end `keeplane code` with distinct statuses and words.
def test_kf_11_distinct_exit_statuses_and_messages(monkeypatch, capsys):
    import sys
    from decimal import Decimal

    from components.cli import keeplane
    from components.cli.server_connection import ConnectionError as Refused

    def attempt(error):
        def run(*args, **kwargs):
            raise error
        monkeypatch.setattr(keeplane.coding, "run", run)
        monkeypatch.setattr(keeplane.sign_in_again, "signed_in", lambda profile: True)
        monkeypatch.setattr(sys, "argv", ["keeplane", "code", "--require-knowledge-tools", "go"])
        status = keeplane.main()
        return status, capsys.readouterr().err

    capped = opencode_adapter.CostCapped(["r"], 1)
    capped.cap = Decimal("0.5")
    status, err = attempt(capped)
    assert status == 125 and "stopped at its cost cap" in err
    status, err = attempt(Refused("The knowledge tools were not offered to the model, so ..."))
    assert status == 1 and "not offered" in err and "cost cap" not in err


# KF-12 Only the knowledge names count as offered: recall alone (no tool cache) is not them,
# and read and search are not needed for the knowledge tools to be offered.
def test_kf_12_offered_names_are_the_knowledge_ones_only(gateway):
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, require_tools=True) as relay:
        assert call(relay.url, body=chat("keeplane_recall", "read", *KB))[0] == 200
    assert relay.offered == sorted(KB)
    with usage_relay.Relay(gateway.url, grant=GRANT, tool_prefix=PREFIX, require_tools=True,
                           clock=Clock()) as relay:
        assert call(relay.url, body=chat("keeplane_recall"))[0] == 409  # recall alone is not them


# KF-13 A turn stopped at its cost cap or its time limit still says which tools it was offered.
@pytest.mark.parametrize("raised", ["cap", "time"])
def test_kf_13_a_stopped_turn_carries_the_offered_names(tmp_path, monkeypatch, knowledge, gateway, raised):
    base, index = knowledge

    def stand_in(command, **kw):
        config = json.loads(kw["env"]["OPENCODE_CONFIG_CONTENT"])
        url = config["providers"]["keeplane"]["settings"]["baseURL"]
        assert call(url, body=chat(*KB), grant=kw["env"]["KEEPLANE_RUNTIME_GRANT"])[0] == 200
        if raised == "cap":
            raise opencode_adapter.CostCapped(command, 1)
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr(opencode_adapter.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(
        c, 0, "opencode v2.0.27\n", ""))
    monkeypatch.setattr(opencode_adapter, "coding_turn", stand_in)
    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir()
    expected = opencode_adapter.CostCapped if raised == "cap" else subprocess.TimeoutExpired
    with pytest.raises(expected) as stopped:
        opencode_adapter.run(str(binary), str(directory), gateway.url, "coder", "Fix it.", GRANT,
                             knowledge=base, index=index, require_knowledge_tools=True,
                             max_usd=__import__("decimal").Decimal("5"), rates=CAP_RATES)
    assert stopped.value.offered_tools == sorted(KB)
