"""Trimming old tool output, recall and the tool-result cache (ADR 034 sections 4 and 5).

Cases: tests/unit/cli-trim-and-recall-cases.md (TR-01 to TR-30).
"""

import io
import json
import os
import re
import stat
import subprocess
import time
from pathlib import Path

import pytest

from components.cli import (
    knowledge_access,
    knowledge_serve,
    opencode_adapter,
    repo_files,
    result_cache,
    result_trim,
    usage_relay,
)
from tests.unit import test_cli_usage as usage_base

PATH = "/v1/chat/completions"
GRANT, Gateway, call = usage_base.GRANT, usage_base.Gateway, usage_base.call
gateway = usage_base.gateway
SMALL = dict(keep=2, threshold=100, batch=2)


def sh(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    sh(folder, "init", "-q", "-b", "main")
    (folder / "a.py").write_text("alpha = 1\nbeta = 2\ngamma = 3\n")
    (folder / "sub").mkdir()
    (folder / "sub" / "b.txt").write_text("needle here\nsecond line\n")
    sh(folder, "add", "-A")
    sh(folder, "commit", "-q", "-m", "first")
    return folder


@pytest.fixture
def cache(tmp_path):
    return result_cache.Cache(tmp_path / "cache" / "results" / "p1")


def conversation(count, size=300, read_path=None):
    """A system message, a first user message and ``count`` tool round trips."""
    messages = [
        {"role": "system", "content": "SYSTEM"},
        {"role": "user", "content": "FIRST USER"},
    ]
    for number in range(count):
        arguments = {"filePath": read_path} if read_path else {"q": number}
        messages.append(
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c%d" % number, "type": "function",
                 "function": {"name": "read", "arguments": json.dumps(arguments)}}]}
        )
        messages.append(
            {"role": "tool", "tool_call_id": "c%d" % number,
             "content": ("output %d " % number) * (size // 9)}
        )
    return messages


def body_of(messages, **extra):
    return json.dumps({"model": "m", "messages": messages, "tools": [{"name": "t"}],
                       **extra}, separators=(",", ":"), ensure_ascii=False).encode()


def do_trim(body, cache, repo, **settings):
    return result_trim.trim(PATH, body, cache, str(repo), **{**SMALL, **settings})


def tool_messages(data):
    return [m for m in data["messages"] if m["role"] == "tool"]


def line_for(text):
    return result_trim.LINE.format(count=len(text), id=result_cache.text_id(text))


# TR-01 The reference line is exact and carries the id of the text.
def test_tr_01_reference_line_is_exact(cache, repo):
    messages = conversation(6)
    text = messages[3]["content"]
    done = do_trim(body_of(messages), cache, repo)
    data = json.loads(done.body)
    first = tool_messages(data)[0]["content"]
    assert first == (
        "[Keeplane trimmed this tool output (%d characters). Call keeplane_recall with "
        'id "%s" to see it again.]' % (len(text), hashlib_id(text))
    )
    assert re.fullmatch(r'.*id "[0-9a-f]{16}".*', first)


def hashlib_id(text):
    import hashlib
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# TR-02 The boundary is floor((n - K) / B) * B and the protected parts never change.
def test_tr_02_protected_parts_and_boundary(cache, repo):
    messages = conversation(9)  # n = 9, K = 2, B = 2: boundary 6
    done = do_trim(body_of(messages), cache, repo)
    data = json.loads(done.body)
    tools = tool_messages(data)
    trimmed = [m["content"].startswith("[Keeplane trimmed") for m in tools]
    assert trimmed == [True] * 6 + [False] * 3
    assert done.results == 6 and done.characters == sum(len(m["content"]) for m in tool_messages({"messages": messages})[:6])
    assert data["messages"][0] == messages[0] and data["messages"][1] == messages[1]
    assert data["tools"] == [{"name": "t"}]
    assert tools[-2:] == tool_messages({"messages": messages})[-2:]
    assert len(data["messages"]) == len(messages)
    assert [m["role"] for m in data["messages"]] == [m["role"] for m in messages]


# TR-03 Nothing is trimmed under the size trigger, with few results, or with trimming off.
def test_tr_03_no_trigger_no_change(cache, repo):
    small = body_of(conversation(9, size=18))
    assert do_trim(small, cache, repo, threshold=10_000).body == small
    few = body_of(conversation(3))
    assert do_trim(few, cache, repo).body == few  # n - K = 1 < B
    assert result_trim.trim(PATH, small, None, str(repo)).body == small


# TR-04 Between two moves the start is identical byte for byte; a move is a multiple of B.
def test_tr_04_the_start_is_stable_between_moves(cache, repo):
    def prefix(count):
        data = json.loads(do_trim(body_of(conversation(count)), cache, repo).body)
        return json.dumps(data["messages"][: 2 + 2 * 6], separators=(",", ":"))
    # n = 8, 9: boundary 6 for both; n = 10: boundary 8
    assert prefix(8) == prefix(9)
    a = json.loads(do_trim(body_of(conversation(9)), cache, repo).body)
    b = json.loads(do_trim(body_of(conversation(10)), cache, repo).body)
    assert [m["content"] for m in tool_messages(a)[:6]] == [m["content"] for m in tool_messages(b)[:6]]
    assert sum(m["content"].startswith("[Keeplane") for m in tool_messages(b)) == 8


# TR-05 The same output gives the same line; a line already trimmed is left as it is.
def test_tr_05_same_line_and_already_trimmed(cache, repo):
    messages = conversation(8)
    messages[3]["content"] = messages[5]["content"] = "same output " * 20
    first = do_trim(body_of(messages), cache, repo)
    data = json.loads(first.body)
    assert tool_messages(data)[0]["content"] == tool_messages(data)[1]["content"]
    again = do_trim(first.body, cache, repo)
    assert again.body == first.body and again.results == 0
    other = do_trim(body_of(messages), cache, repo)
    assert other.body == first.body  # a function of the request alone


# TR-06 A reference line counts as the length it stands for toward the trigger.
def test_tr_06_trimmed_lines_keep_their_size_for_the_trigger(cache, repo):
    messages = conversation(8)
    done = do_trim(body_of(messages), cache, repo, threshold=500)
    assert done.results == 6
    # the early results are lines now, the later two hold the rest, yet the total
    # (still counted untrimmed) is above the trigger, so the request is stable
    assert do_trim(done.body, cache, repo, threshold=500).body == done.body


# TR-07 Other bodies pass byte for byte.
@pytest.mark.parametrize("path,body", [
    ("/v1/responses", body_of(conversation(9))),
    ("/v1/chat/completions", b"not json"),
    ("/v1/chat/completions", b'{"model":"m","input":"x"}'),
    ("/v1/chat/completions", b""),
])
def test_tr_07_other_bodies_untouched(cache, repo, path, body):
    assert result_trim.trim(path, body, cache, str(repo), **SMALL).body == body


# TR-08 A text-parts tool result is trimmed and an unreadable one is left.
def test_tr_08_text_parts_and_odd_content(cache, repo):
    messages = conversation(8)
    messages[3]["content"] = [{"type": "text", "text": "x" * 200}, {"type": "text", "text": "y" * 200}]
    messages[5]["content"] = [{"type": "image_url", "image_url": {"url": "u"}}]
    data = json.loads(do_trim(body_of(messages), cache, repo).body)
    tools = tool_messages(data)
    assert "400 characters" in tools[0]["content"]
    assert tools[1]["content"] == [{"type": "image_url", "image_url": {"url": "u"}}]


# TR-09 A short result is not replaced by a longer line.
def test_tr_09_short_results_stay(cache, repo):
    messages = conversation(8)
    messages[3]["content"] = "ok"
    data = json.loads(do_trim(body_of(messages), cache, repo).body)
    assert tool_messages(data)[0]["content"] == "ok"


# TR-10 The full text is stored before it is replaced; a failed store leaves the result.
def test_tr_10_stored_before_replaced(cache, repo, monkeypatch):
    messages = conversation(8)
    do_trim(body_of(messages), cache, repo)
    text = messages[3]["content"]
    assert cache.get_recall(result_cache.text_id(text))["text"] == text
    def broken(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(cache, "put_recall", broken)
    other = conversation(8, size=400)
    kept = do_trim(body_of(other), cache, repo)
    assert kept.results == 0 and kept.body == body_of(other)


# --- breakpoints ------------------------------------------------------------


def marks(data):
    return [i for i, m in enumerate(data["messages"])
            if isinstance(m.get("content"), list)
            and any("prompt_cache_breakpoint" in part for part in m["content"])]


# TR-11 With trimming: markers on the last system message, the last trimmed result and the last message.
def test_tr_11_breakpoint_on_the_last_trimmed_result(cache, repo):
    done = do_trim(body_of(conversation(9)), cache, repo)
    changed = usage_relay.with_breakpoints(PATH, done.body, done.last)
    data = json.loads(changed)
    tool_positions = [i for i, m in enumerate(data["messages"]) if m["role"] == "tool"]
    assert marks(data) == [0, tool_positions[5], len(data["messages"]) - 1]
    assert done.last == tool_positions[5]


# TR-12 Without trimming the markers are as they were.
def test_tr_12_without_trimming_as_before():
    body = body_of(conversation(4))
    data = json.loads(usage_relay.with_breakpoints(PATH, body))
    assert marks(data) == [0, 1, len(data["messages"]) - 1]  # system, last user text, last
    assert usage_relay.with_breakpoints(PATH, body, None) == usage_relay.with_breakpoints(PATH, body)


# --- through the relay ------------------------------------------------------


def settings(cache, repo, **more):
    return result_trim.Settings(cache, str(repo), **{**SMALL, **more})


def relayed(gateway, trimming, body, prompt_cache=False, **more):
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, trimming=trimming,
                           prompt_cache=prompt_cache, **more) as relay:
        assert call(relay.url, body=body)[0] == 200
    counts = relay.usage()  # after the relay closed: every answer is counted
    return Gateway.seen[0]["body"], counts


# TR-13 Off by default: the exact bytes go on, and usage() has no new fields.
def test_tr_13_relay_off_is_byte_for_byte(gateway):
    body = body_of(conversation(9))
    sent, counts = relayed(gateway, None, body)
    assert sent == body
    assert set(counts["m"]) == set(usage_relay.COUNTS)


# TR-14 On: the gateway gets the trimmed body, the right length, and the usage record the counts.
def test_tr_14_relay_trims_and_counts(gateway, cache, repo):
    body = body_of(conversation(9))
    sent, counts = relayed(gateway, settings(cache, repo), body)
    assert sent != body and json.loads(sent)["messages"][:2] == json.loads(body)["messages"][:2]
    assert counts["m"]["trimmed_results"] == 6
    assert counts["m"]["trimmed_chars"] > 0
    assert Gateway.seen[0]["headers"]["Content-Length"] == str(len(sent))
    # Two identical requests give identical bodies.
    again, _ = relayed(gateway, settings(cache, repo), body)
    assert again == sent


# TR-15 With provider markers on, trimming and markers work together.
def test_tr_15_relay_with_breakpoints(gateway, cache, repo):
    sent, _ = relayed(gateway, settings(cache, repo), body_of(conversation(9)), prompt_cache=True)
    data = json.loads(sent)
    assert len(marks(data)) == 3


# --- the tool-result cache --------------------------------------------------


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# TR-16 Folders 0700, files 0600, written whole.
def test_tr_16_modes(cache):
    cache.put_recall("some text " * 10, tool="read")
    cache.put_answer("a" * 64, "answer")
    for folder in (cache.folder, cache.folder / "recall", cache.folder / "answers"):
        assert mode(folder) == 0o700
    files = [p for p in cache.folder.rglob("*") if p.is_file()]
    assert files and all(mode(p) == 0o600 for p in files)
    assert not [p for p in files if p.name.endswith(".tmp")]


# TR-17 The folder follows the environment: the override, XDG_CACHE_HOME, then ~/.cache.
def test_tr_17_folder_locations(tmp_path):
    assert result_cache.folder_for("p", {"KEEPLANE_RESULT_CACHE": str(tmp_path / "x")}) == tmp_path / "x"
    got = result_cache.folder_for("proj-1", {"XDG_CACHE_HOME": str(tmp_path)})
    assert got == tmp_path / "keeplane" / "results" / "proj-1"
    assert result_cache.folder_for("../evil", {"XDG_CACHE_HOME": str(tmp_path)}).name == "local"


# TR-18 Eviction by age (7 days from last use) and by size (least recently used first).
def test_tr_18_eviction(tmp_path):
    clock = [1_000_000.0]
    cache = result_cache.Cache(tmp_path / "c", clock=lambda: clock[0])
    old = cache.put_recall("old " * 50)
    cache.put_recall("new " * 50)
    os.utime(cache.path("recall", old), (clock[0] - 8 * 86400, clock[0] - 8 * 86400))
    assert cache.evict() == 1
    assert cache.get_recall(old) is None
    # a use refreshes the last-use time
    kept = cache.put_recall("kept " * 50)
    os.utime(cache.path("recall", kept), (clock[0] - 6 * 86400,) * 2)
    cache.get_recall(kept)
    clock[0] += 2 * 86400
    assert cache.evict() == 0
    # size: oldest go first
    for number in range(5):
        key = "%064x" % number
        cache.put_answer(key, "x" * 1000)
        os.utime(cache.path("answers", key), (clock[0] - 100 + number,) * 2)
    removed = cache.evict(max_bytes=3000)
    assert removed >= 3
    assert cache.get_answer("%064x" % 4) == "x" * 1000
    assert cache.get_answer("%064x" % 0) is None


# --- the tool server --------------------------------------------------------


def serve(repo, results, *calls, base=None, index=None):
    data = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}}) + "\n"
                   for i, (name, arguments) in enumerate(calls, 1))
    sink = io.BytesIO()
    assert knowledge_serve.serve(base, index, io.BytesIO(data.encode()), sink,
                                 repo=str(repo), results=str(results)) == 0
    out = [json.loads(line) for line in sink.getvalue().splitlines()]
    return [(r["result"]["isError"], r["result"]["content"][0]["text"]) if "result" in r else r for r in out]


def listing(repo, results, **more):
    sink = io.BytesIO()
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
    knowledge_serve.serve(more.get("base"), more.get("index"), io.BytesIO(request.encode()), sink,
                          repo=str(repo), results=str(results),
                          cache_answers=more.get("cache_answers", True))
    return [t["name"] for t in json.loads(sink.getvalue())["result"]["tools"]]


# TR-19 With no knowledge base the server offers exactly recall, read and search.
def test_tr_19_tools_only(repo, cache):
    assert listing(repo, cache.folder) == ["recall", "read", "search"]


# TR-20 Recall gives a trimmed output back, in a repo with no knowledge base.
def test_tr_20_recall(repo, cache):
    text = "long output line\n" * 40
    name = cache.put_recall(text, tool="bash")
    [(error, answer)] = serve(repo, cache.folder, ("recall", {"id": name}))
    assert not error and answer == text


# TR-21 Recall of a changed file is refused; of an unchanged one it is given.
def test_tr_21_recall_of_a_changed_file(repo, cache):
    messages = conversation(8, read_path="a.py")
    done = do_trim(body_of(messages), cache, repo)
    assert done.results == 6
    name = result_cache.text_id(messages[3]["content"])
    assert serve(repo, cache.folder, ("recall", {"id": name}))[0][1] == messages[3]["content"]
    (repo / "a.py").write_text("changed\n")
    [(error, answer)] = serve(repo, cache.folder, ("recall", {"id": name}))
    assert answer == "That file has changed since; read it again." and messages[3]["content"] not in answer
    entry = cache.get_recall(name)
    assert entry["tool"] == "read" and entry["path"] == "a.py" and len(entry["head"]) == 40


# TR-22 Unknown or malformed ids, long outputs in parts.
def test_tr_22_recall_edges(repo, cache):
    [(_, missing)] = serve(repo, cache.folder, ("recall", {"id": "0" * 16}))
    assert "Nothing is stored" in missing
    [(error, _)] = serve(repo, cache.folder, ("recall", {"id": "../../etc/passwd"}))
    assert error
    text = "z" * 20000
    name = cache.put_recall(text)
    [(_, first)] = serve(repo, cache.folder, ("recall", {"id": name}))
    assert len(first) < 8000 and "offset 7500" in first
    [(_, second)] = serve(repo, cache.folder, ("recall", {"id": name, "offset": 7500}))
    assert second.startswith("z")


# TR-23 Read and search work inside the tree; outside, links and .git are refused.
def test_tr_23_read_and_search(repo, cache, tmp_path):
    [(e1, text)] = serve(repo, cache.folder, ("read", {"path": "a.py", "start_line": 2, "end_line": 3}))
    assert not e1 and "2: beta = 2" in text and "1: alpha" not in text
    [(e2, found)] = serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert not e2 and "sub/b.txt:1: needle here" in found
    [(_, regex)] = serve(repo, cache.folder, ("search", {"pattern": r"^be\w+", "regex": True, "path": "*.py"}))
    assert "a.py:2:" in regex


@pytest.mark.parametrize("bad", ["../outside.txt", "/etc/passwd", ".git/HEAD", "sub/../.git/config", "link.txt", "dirlink/x"])
def test_tr_24_refused_paths(repo, cache, tmp_path, bad):
    (tmp_path / "outside.txt").write_text("secret")
    (repo / "link.txt").symlink_to(tmp_path / "outside.txt")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "x").write_text("secret")
    (repo / "dirlink").symlink_to(tmp_path / "dir")
    [(error, text)] = serve(repo, cache.folder, ("read", {"path": bad}))
    assert error and "secret" not in text
    [(error, text)] = serve(repo, cache.folder, ("search", {"pattern": "secret", "path": bad}))
    assert error


# TR-25 Search does not go into .git, through links or into binary files.
def test_tr_25_search_skips(repo, cache, tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "f.txt").write_text("linked secret")
    (repo / "out").symlink_to(tmp_path / "out")
    (repo / "bin.dat").write_bytes(b"\0\1 linked secret")
    (repo / ".git" / "extra").write_text("linked secret")
    [(_, text)] = serve(repo, cache.folder, ("search", {"pattern": "linked secret"}))
    assert "no match" in text


# TR-26 Output is neutralised: {env: and {file: never reach the runtime.
def test_tr_26_neutralised(repo, cache):
    (repo / "c.txt").write_text("x {env:SECRET} y {file:/etc/passwd}\n")
    [(_, text)] = serve(repo, cache.folder, ("read", {"path": "c.txt"}))
    assert "{env:" not in text and "{file:" not in text
    name = cache.put_recall("a {env:HOME} b")
    [(_, recalled)] = serve(repo, cache.folder, ("recall", {"id": name}))
    assert "{env:" not in recalled


# TR-27 Keys: the same call hits; an edit, a new commit or a rebuilt index misses.
def test_tr_27_cache_keys(repo, cache):
    call_read = ("read", {"path": "a.py"})
    call_search = ("search", {"pattern": "needle"})
    def counts():
        return result_cache.read_stats(cache.folder)
    serve(repo, cache.folder, call_read, call_search)
    assert counts()["cache_misses"] == {"read": 1, "search": 1}
    serve(repo, cache.folder, call_read, call_search)
    assert counts()["cache_hits"] == {"read": 1, "search": 1}
    (repo / "a.py").write_text("alpha = 1\nbeta = 22\ngamma = 3\n")
    serve(repo, cache.folder, call_read, call_search)
    assert counts()["cache_misses"] == {"read": 2, "search": 2}  # the search key holds the change digest
    sh(repo, "commit", "-aq", "-m", "second")
    serve(repo, cache.folder, call_read, call_search)
    assert counts()["cache_misses"] == {"read": 3, "search": 3}
    serve(repo, cache.folder, call_read, call_search)
    assert counts()["cache_hits"] == {"read": 2, "search": 2}


# TR-28 The same holds for the question tools: the index hash is part of the key.
def test_tr_28_knowledge_tool_keys(repo, cache, tmp_path):
    root = Path(__file__).resolve().parents[1] / "fixtures" / "knowledge"
    import shutil
    base, index = tmp_path / "kb", tmp_path / "idx"
    shutil.copytree(root / "sample", base)
    shutil.copytree(root / "index-sample", index)
    ask = ("kb_tests_for", {"path": "tools/sync.py"})
    first = serve(repo, cache.folder, ask, base=base, index=index)
    again = serve(repo, cache.folder, ask, base=base, index=index)
    assert first == again and not first[0][0]
    stats = result_cache.read_stats(cache.folder)
    assert stats["cache_hits"] == {"kb_tests_for": 1} and stats["cache_misses"] == {"kb_tests_for": 1}
    manifest = json.loads((index / "manifest.json").read_text())
    manifest["history"]["commits"] += 1  # a rebuilt index
    (index / "manifest.json").write_text(json.dumps(manifest))
    serve(repo, cache.folder, ask, base=base, index=index)
    assert result_cache.read_stats(cache.folder)["cache_misses"] == {"kb_tests_for": 2}
    # with a knowledge base the server offers its seven tools and the three more
    assert listing(repo, cache.folder, base=base, index=index)[-3:] == ["recall", "read", "search"]


# TR-29 A failed question is not kept; extension tools cannot take the new names.
def test_tr_29_errors_and_reserved_names(repo, cache, tmp_path):
    [(error, _)] = serve(repo, cache.folder, ("read", {"path": "missing.txt"}))
    assert error
    assert not list((cache.folder / "answers").iterdir())
    [reply] = serve(repo, cache.folder, ("kb_uses", {"target": "x"}))
    assert reply["error"]["code"] == -32602  # no knowledge base: no knowledge tools


# TR-30 The server's settings entry is the reviewed one, with or without a knowledge base.
def test_tr_30_settings_entry(repo, cache):
    entry = knowledge_access.server_entry(None, None, str(repo), str(cache.folder))
    assert "--knowledge" not in entry["command"] and "--repo" in entry["command"]
    assert knowledge_access.entry_is_reviewed(entry, None, None, str(repo), str(cache.folder))
    assert not knowledge_access.entry_is_reviewed(entry, None, None, str(repo), "/elsewhere")
    assert knowledge_access.server_entry("/k", "/i")["command"][-4:] == ["--knowledge", str(Path("/k").resolve()), "--index", str(Path("/i").resolve())]


# --- the runtime's settings and `keeplane code` ------------------------------

from tests.unit import test_knowledge_serve as served  # noqa: E402
from components.cli import coding  # noqa: E402


def launched(tmp_path, monkeypatch, **options):
    seen = {}

    def version(command, **kw):
        return subprocess.CompletedProcess(command, 0, "opencode v2.0.27\n", "")

    def turn(command, **kw):
        seen["env"] = kw["env"]
        return subprocess.CompletedProcess(command, 0, "", "")

    binary = tmp_path / "runtime"
    binary.touch()
    directory = tmp_path / "repository"
    directory.mkdir(exist_ok=True)
    monkeypatch.setattr(opencode_adapter.subprocess, "run", version)
    monkeypatch.setattr(opencode_adapter, "coding_turn", turn)
    opencode_adapter.run(str(binary), str(directory), served.GATEWAY, "coder", "Fix it.",
                         "synthetic-grant", **options)
    return json.loads(seen["env"]["OPENCODE_CONFIG_CONTENT"]), directory


# TR-31 Without trimming the settings are exactly what they were.
def test_tr_31_settings_unchanged_by_default(tmp_path, monkeypatch):
    config, _ = launched(tmp_path, monkeypatch)
    assert "mcp" not in config


# TR-32 With the tools and no knowledge base: one reviewed server, tools only.
def test_tr_32_settings_with_tools_only(tmp_path, monkeypatch, cache):
    results = str(cache.folder)
    config, directory = launched(tmp_path, monkeypatch,
                                 tools={"repo": str(tmp_path / "repository"), "results": results})
    command = config["mcp"]["servers"]["keeplane"]["command"]
    assert "--repo" in command
    assert "--knowledge" not in command and "--results" in command


# TR-33 With a knowledge base but no index folder the note stays and the server is tools only.
def test_tr_33_note_only_with_tools(tmp_path, monkeypatch, cache):
    base = tmp_path / "kb"
    import shutil
    shutil.copytree(served.SAMPLE, base)
    config, _ = launched(tmp_path, monkeypatch, knowledge=base, index=None,
                         tools={"repo": str(tmp_path / "repository"), "results": str(cache.folder)})
    command = config["mcp"]["servers"]["keeplane"]["command"]
    assert "--knowledge" not in command and "--repo" in command


# TR-34 With a knowledge base and an index the server has everything; the note asks for the cached tools.
def test_tr_34_knowledge_and_tools(tmp_path, monkeypatch, cache):
    base, index = tmp_path / "kb", tmp_path / "idx"
    import shutil
    shutil.copytree(served.SAMPLE, base)
    shutil.copytree(served.INDEX, index)
    config, _ = launched(tmp_path, monkeypatch, knowledge=base, index=index,
                         tools={"repo": str(tmp_path / "repository"), "results": str(cache.folder)})
    command = config["mcp"]["servers"]["keeplane"]["command"]
    assert "--knowledge" in command and "--index" in command and "--results" in command
    note = knowledge_access.note(base, tools=True, extensions=[], cached=True)
    assert len(note) <= 1200 and "keeplane_read" in note and "keeplane_recall" in note


# TR-35 The reviewed shape refuses an extra or different server, and odd paths.
def test_tr_35_settings_check(tmp_path, cache):
    relay = "http://127.0.0.1:41234/v1"
    tools = {"repo": str(tmp_path), "results": str(cache.folder)}
    config = served.settings(relay)
    config["mcp"] = {"servers": {"keeplane": knowledge_access.server_entry(None, None, **tools)}}
    opencode_adapter.check_settings(config, relay, None, tools=tools)
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(config, relay, None)  # a server nobody asked for
    other = dict(tools, results="/elsewhere")
    with pytest.raises(ValueError):
        opencode_adapter.check_settings(config, relay, None, tools=other)


# TR-36 `keeplane code` keeps tool results unless told not to (trimming follows the provider, see the settings); a path the runtime would expand turns it off.
def test_tr_36_default_on_and_switches(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("KEEPLANE_RESULT_CACHE", raising=False)
    monkeypatch.delenv("KEEPLANE_TRIM", raising=False)
    repo = tmp_path / "work"
    repo.mkdir()
    trimming, tools = coding.trimming_setup(repo, "p-1", None, None)
    assert trimming.keep == 6 and trimming.threshold == 24000 and trimming.batch == 8
    assert tools == {"repo": str(repo), "results": str(tmp_path / "xdg/keeplane/results/p-1")}
    assert mode(tools["results"]) == 0o700
    assert coding.trimming_setup(repo, "p-1", False, None) == (None, None)
    monkeypatch.setenv("KEEPLANE_TRIM", "0")
    assert coding.trimming_setup(repo, "p-1", None, None) == (None, None)
    monkeypatch.delenv("KEEPLANE_TRIM")
    odd = tmp_path / "a{env:X}"
    odd.mkdir()
    told = []
    assert coding.trimming_setup(odd, "p-1", None, told.append) == (None, None) and told


# --- failing closed -----------------------------------------------------------


# TR-37 Without Git a search is refused (it can't know what is ignored); a read is still kept by file content.
def test_tr_37_no_git_means_no_search(tmp_path, cache):
    folder = tmp_path / "nogit"
    folder.mkdir()
    (folder / "f.txt").write_text("needle one\n")
    first = serve(folder, cache.folder, ("search", {"pattern": "needle"}))
    assert first[0][0] and "Git" in first[0][1]
    assert not list((cache.folder / "answers").iterdir())
    serve(folder, cache.folder, ("read", {"path": "f.txt"}))
    serve(folder, cache.folder, ("read", {"path": "f.txt"}))
    assert result_cache.read_stats(cache.folder)["cache_hits"] == {"read": 1}


# TR-38 More changed files than the digest covers means no kept answer.
def test_tr_38_too_many_changes(repo, cache, monkeypatch):
    monkeypatch.setattr(repo_files, "MAX_CHANGED", 1)
    (repo / "x1").write_text("1")
    (repo / "x2").write_text("2")
    assert repo_files.change_digest(str(repo)) is None
    serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert not list((cache.folder / "answers").iterdir())


# TR-39 A regular expression that never ends is stopped, and the server answers.
def test_tr_39_runaway_expression(repo, cache, monkeypatch):
    monkeypatch.setattr(repo_files, "SEARCH_SECONDS", 1)
    (repo / "evil.txt").write_text("a" * 60 + "b\n")
    started = time.monotonic()
    [(error, text)] = serve(repo, cache.folder, ("search", {"pattern": "(a+)+$", "regex": True}))
    assert error and "too long" in text and time.monotonic() - started < 10
    [(error, _)] = serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert not error


# TR-40 A lone surrogate in a tool result never breaks the request.
def test_tr_40_lone_surrogate(gateway, cache, repo):
    messages = conversation(9)
    messages[3]["content"] = "emoji cut \\ud83d here " * 20
    body = json.dumps({"model": "m", "messages": messages}).encode()  # escaped, as a runtime sends it
    sent, counts = relayed(gateway, settings(cache, repo), body, prompt_cache=True,
                           context_window=100)  # over the limit: cache mode trims
    assert counts["m"]["trimmed_results"] >= 1
    json.loads(sent)


# TR-41 A failure inside trimming sends the request on as it was.
def test_tr_41_a_failing_trimmer_is_skipped(gateway, repo, cache):
    class Broken:
        def apply(self, path, body):
            raise RuntimeError("boom")

    body = body_of(conversation(9))
    sent, _ = relayed(gateway, Broken(), body)
    assert sent == body


# TR-42 Ignored files are never searched or kept; an untracked, not ignored file is searched.
def test_tr_42_ignored_files(repo, cache):
    (repo / ".gitignore").write_text(".env\nbuild/\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    (repo / ".env").write_text("TOKEN=hunter2 needle\n")
    (repo / "build").mkdir()
    (repo / "build" / "o.txt").write_text("needle in build\n")
    (repo / "new.txt").write_text("needle untracked\n")
    [(_, text)] = serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert "hunter2" not in text and "build/" not in text and "new.txt:1" in text
    [(_, text)] = serve(repo, cache.folder, ("search", {"pattern": "hunter2", "path": ".env"}))
    assert "no match" in text
    # reading an ignored file is answered but never kept
    [(error, text)] = serve(repo, cache.folder, ("read", {"path": ".env"}))
    assert not error and "hunter2" in text
    assert not any("TOKEN=hunter2" in p.read_text() for p in (cache.folder / "answers").iterdir())


# TR-43 An edit to an ignored file does not change what a search says or keeps.
def test_tr_43_edit_to_an_ignored_file(repo, cache):
    (repo / ".gitignore").write_text("secret.txt\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-q", "-m", "ignore")
    (repo / "secret.txt").write_text("needle old\n")
    ask = ("search", {"pattern": "needle"})
    first = serve(repo, cache.folder, ask)
    (repo / "secret.txt").write_text("needle new\n")
    second = serve(repo, cache.folder, ask)
    assert first == second and "secret" not in first[0][1]


# TR-44 A search that stopped at its limits is answered but not kept.
def test_tr_44_incomplete_search_not_kept(repo, cache, monkeypatch):
    monkeypatch.setattr(repo_files, "MAX_FILES", 1)
    serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert not list((cache.folder / "answers").iterdir())


# TR-45 A named pipe in the tree never hangs a read, a search or the relay's trimming.
def test_tr_45_fifo(repo, cache, tmp_path):
    os.mkfifo(repo / "pipe")
    [(error, text)] = serve(repo, cache.folder, ("read", {"path": "pipe"}))
    assert error
    [(error, _)] = serve(repo, cache.folder, ("search", {"pattern": "needle"}))
    assert not error
    assert repo_files.file_hash(str(repo), "pipe") is None
    messages = conversation(8, read_path="pipe")
    done = do_trim(body_of(messages), cache, repo)
    assert done.results == 6  # trimmed without waiting on the pipe


# TR-46 A file edited after the tool read it is not recalled as it was, even though it
# was only trimmed later: the entry and the file's hash are taken the first time the relay sees the result.
def test_tr_46_recall_staleness(repo, cache):
    early = conversation(3, read_path="a.py")  # the request right after the read
    do_trim(body_of(early), cache, repo)
    (repo / "a.py").write_text("edited\n")
    later = conversation(8, read_path="a.py")
    for number in (0, 1, 2):
        later[3 + 2 * number]["content"] = early[3 + 2 * number]["content"]
    done = do_trim(body_of(later), cache, repo)
    assert done.results == 6
    name = result_cache.text_id(early[3]["content"])
    [(_, answer)] = serve(repo, cache.folder, ("recall", {"id": name}))
    assert answer == "That file has changed since; read it again."


# TR-47 The cache folder is made 0700 even if it existed wider, and not used if someone else owns it.
def test_tr_47_folder_ownership(tmp_path, monkeypatch):
    folder = tmp_path / "wide"
    folder.mkdir(mode=0o755)
    os.chmod(folder, 0o755)
    result_cache.Cache(folder)
    assert mode(folder) == 0o700
    monkeypatch.setattr(os, "geteuid", lambda: os.stat(folder).st_uid + 1)
    with pytest.raises(OSError):
        result_cache.Cache(folder)


# TR-48 A huge number in a reference-like line is not read as a reference.
def test_tr_48_reference_digits():
    line = result_trim.LINE.format(count=10**16, id="0" * 16)
    assert result_trim.REFERENCE.fullmatch(line) is None


# TR-49 The trimmed-result marker follows the anthropic-only gate: other kinds are trimmed but get no markers.
@pytest.mark.parametrize("kind,expected", [("anthropic", 3), ("openai", 0), ("other", 0)])
def test_tr_49_markers_follow_the_provider_kind(gateway, cache, repo, kind, expected):
    body = body_of(conversation(9))
    Gateway.seen.clear()
    with usage_relay.Relay(gateway.url, grant=GRANT, prompt_cache=True, provider_kind=kind,
                           context_window=100,  # over the limit, so cache mode trims
                           trimming=settings(cache, repo)) as relay:
        assert call(relay.url, body=body)[0] == 200
    data = json.loads(Gateway.seen[0]["body"])
    assert len(marks(data)) == expected
    assert sum(m["content"].startswith("[Keeplane") if isinstance(m["content"], str) else m["content"][0]["text"].startswith("[Keeplane") for m in data["messages"] if m["role"] == "tool") == 6


def note_sources(config):
    plugin = config["plugins"][0]
    return "".join(row["content"] for row in plugin["options"]["sources"])


# TR-50 With the tool-result cache off and trimming allowed, the tool server offers only
# keeplane_recall and the runtime gets no note asking it to prefer Keeplane's tools; with
# the cache on nothing changes (ADR 034 section 4).
def test_tr_50_tool_cache_off_offers_only_recall_and_no_prefer_note(tmp_path, monkeypatch, cache, repo):
    assert listing(repo, cache.folder, cache_answers=False) == ["recall"]
    assert listing(repo, cache.folder) == ["recall", "read", "search"]
    import shutil
    base, index = tmp_path / "kb", tmp_path / "idx"
    shutil.copytree(served.SAMPLE, base)
    shutil.copytree(served.INDEX, index)
    folders = {"repo": str(tmp_path / "repository"), "results": str(cache.folder)}
    on, _ = launched(tmp_path, monkeypatch, knowledge=base, index=index, tools=dict(folders))
    off, _ = launched(tmp_path, monkeypatch, knowledge=base, index=index,
                      tools=dict(folders, no_cache=True))
    assert "--no-tool-cache" not in on["mcp"]["servers"]["keeplane"]["command"]
    assert "--no-tool-cache" in off["mcp"]["servers"]["keeplane"]["command"]
    assert "Prefer keeplane_read" in note_sources(on)
    assert "keeplane_read" in note_sources(on)
    assert "Prefer keeplane_read" not in note_sources(off)
    assert "keeplane_read" not in note_sources(off) and "keeplane_search" not in note_sources(off)
