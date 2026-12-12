"""The result-store extension point (`keeplane.result_stores`) and the optional
sources of an extension question tool's answer.

Cases: tests/unit/result-store-cases.md (RST-01 to RST-09). The test-only package
is tests/support/sample_store_ext/; its `.dist-info` folder registers a store
factory, and tests write more `.dist-info` folders for the other cases.
"""

import importlib
import io
import json
import shutil
import sys
from importlib import metadata
from pathlib import Path

import pytest

from components.cli import knowledge_serve, result_store

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests/fixtures/knowledge/sample"
INDEX = ROOT / "tests/fixtures/knowledge/index-sample"
STORE_EXT = ROOT / "tests/support/sample_store_ext"
TOOL_EXT = ROOT / "tests/support/sample_tool_ext"
KEY = "a" * 64
PROJECT = "11111111-1111-1111-1111-111111111111"


@pytest.fixture(autouse=True)
def fresh():
    result_store.reset()
    module = sys.modules.get("sample_store_ext_store")
    if module:
        module.CALLS.clear()
    yield
    result_store.reset()


@pytest.fixture
def only(tmp_path, monkeypatch):
    """Install a store: the object of the test package registered by a new distribution."""

    def add(obj, distribution="only-store-ext"):
        monkeypatch.syspath_prepend(str(STORE_EXT))
        site = tmp_path / ("site-" + distribution)
        info = site / (distribution.replace("-", "_") + "-0.0.0.dist-info")
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % distribution
        )
        (info / "entry_points.txt").write_text(
            "[keeplane.result_stores]\nstore = sample_store_ext_store:%s\n" % obj
        )
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()

    return add


@pytest.fixture
def installed(only):
    only("FACTORY", "default-store-ext")


def calls():
    return importlib.import_module("sample_store_ext_store").CALLS


# RST-01 Nothing installed: nothing is asked or sent.
def test_rst_01_with_no_store_installed_nothing_happens(capsys):
    assert result_store.load() is None
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None
    assert result_store.send("keeplane_read", KEY, PROJECT, "text", ["repo"]) is False
    assert capsys.readouterr().err == ""


# RST-02 A store is asked after a miss and given a write, with the sources unchanged.
def test_rst_02_get_and_put_with_sources(installed):
    assert result_store.fetch("keeplane_search", KEY, PROJECT) is None
    assert result_store.send("keeplane_search", KEY, PROJECT, "found it", ["repo"])
    assert result_store.fetch("keeplane_search", KEY, PROJECT) == {
        "text": "found it",
        "sources": ["repo"],
    }
    assert calls() == [
        ("get", KEY, PROJECT),
        ("put", KEY, PROJECT, "found it", ["repo"]),
        ("get", KEY, PROJECT),
    ]


@pytest.mark.parametrize("obj", ["FACTORY", "CLASS", "INSTANCE"])
def test_rst_02_a_factory_a_class_or_an_object_is_a_store(obj, only):
    only(obj)
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", ["a", "b"])
    assert result_store.fetch("keeplane_read", KEY, PROJECT)["sources"] == ["a", "b"]


@pytest.mark.parametrize(
    "tool, allowed",
    [
        ("keeplane_read", True),
        ("keeplane_search", True),
        ("keeplane_kb_uses", True),
        ("kb_echo", True),
        ("keeplane_recall", False),
        ("recall", False),
        ("stored_answer", False),
        ("keeplane_other", False),
        (None, False),
    ],
)
def test_rst_03_only_read_search_and_question_tools_reach_a_store(
    tool, allowed, installed
):
    assert result_store.send(tool, KEY, PROJECT, "x", []) is allowed
    result_store.fetch(tool, KEY, PROJECT)
    assert bool(calls()) is allowed


# RST-03 Recall entries never reach a store, whatever tool name or key is passed.
def test_rst_03_a_recall_id_is_never_sent_or_asked(installed):
    recall_id = "0123456789abcdef"
    for tool in ("keeplane_read", "keeplane_search", "keeplane_recall"):
        assert result_store.fetch(tool, recall_id, PROJECT) is None
        assert result_store.send(tool, recall_id, PROJECT, "text", []) is False
    assert result_store.send("keeplane_recall", KEY, PROJECT, "text", []) is False
    assert calls() == []


def test_rst_03_a_bad_key_or_project_is_never_sent(installed):
    for key, project in [("A" * 64, PROJECT), (KEY, "../x"), (KEY, ""), (KEY, 5)]:
        assert result_store.fetch("keeplane_read", key, project) is None
        assert result_store.send("keeplane_read", key, project, "t", []) is False
    assert calls() == []


# RST-04 A failure, a timeout or a bad answer is a miss with one warning line.
def test_rst_04_a_failure_is_a_miss_with_one_line(only, capsys):
    only("FAILING")
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "miss (RuntimeError)" in err[0]
    assert "secret detail" not in err[0]
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", []) is False
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "skipped (RuntimeError)" in err[0]


def test_rst_04_a_slow_store_is_a_miss_after_the_timeout(only, monkeypatch, capsys):
    only("SLOW")
    monkeypatch.setattr(result_store, "TIMEOUT", 0.2)
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None
    assert "timed out" in capsys.readouterr().err
    # The call may still be running, so the store is not asked again in this process.
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", []) is False
    assert result_store.load() is None
    assert capsys.readouterr().err == ""


def test_rst_04_the_timeout_is_two_seconds():
    assert result_store.TIMEOUT == 2


def test_rst_04_an_answer_of_the_wrong_shape_is_a_miss(only, capsys):
    only("ODD")
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None
    assert "not valid" in capsys.readouterr().err


def test_rst_04_a_store_that_prints_sends_nothing_to_stdout(only, capsys):
    only("PRINTING")
    assert result_store.fetch("keeplane_read", KEY, PROJECT)["text"] == "printed"
    out = capsys.readouterr()
    assert "NOISE" not in out.out and "NOISE" in out.err
    assert sys.stdout is not sys.stderr


# RST-05 A store that does not load is none, with a warning, and never raises.
@pytest.mark.parametrize("obj", ["BROKEN", "NOT_A_STORE", "NO_SUCH_OBJECT"])
def test_rst_05_a_broken_registration_is_ignored(obj, only, capsys):
    only(obj)
    assert result_store.load() is None
    assert "was not used" in capsys.readouterr().err
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None


# RST-06 At most one store: with two installed, none is used.
def test_rst_06_two_stores_means_none(installed, only, capsys):
    only("INSTANCE", "second-store-ext")
    assert result_store.load() is None
    assert "2 stores are installed" in capsys.readouterr().err
    assert result_store.fetch("keeplane_read", KEY, PROJECT) is None
    assert calls() == []


# RST-07 Both Python forms of entry_points.
def test_rst_07_both_entry_point_forms(installed, monkeypatch):
    point = result_store.entry_points()[0]

    class Old(dict):
        pass

    monkeypatch.setattr(
        metadata,
        "entry_points",
        lambda: Old({result_store.GROUP: [point]}),
    )
    assert result_store.entry_points() == [point]

    class New(list):
        def select(self, group):
            return [point] if group == result_store.GROUP else []

    monkeypatch.setattr(metadata, "entry_points", lambda: New())
    assert result_store.entry_points() == [point]


# RST-08 Sources: text as before, or text with labels.
def test_rst_08_split_answer():
    assert result_store.split_answer("plain") == ("plain", [])
    assert result_store.split_answer({"text": "t", "sources": ["a", "b"]}) == (
        "t",
        ["a", "b"],
    )
    assert result_store.split_answer({"text": "t"}) == ("t", [])
    assert result_store.split_answer({"sources": ["a"]}) == (None, [])
    assert result_store.split_answer(5) == (None, [])


def test_rst_08_bad_sources_are_dropped_and_the_text_kept(capsys):
    for bad in (["x" * 121], ["a"] * 21, [1], "alpha", [""]):
        assert result_store.split_answer({"text": "t", "sources": bad}) == ("t", [])
    assert "sources were ignored" in capsys.readouterr().err
    assert (
        result_store.split_answer({"text": "t", "sources": ["a"] * 20})[1] == ["a"] * 20
    )
    assert result_store.split_answer({"text": "t", "sources": ["x" * 120]})[1]


def test_rst_08_labels_are_validated_and_never_rewritten():
    labels = ["a {env:HOME}", "b c"]
    assert result_store.split_answer({"text": "t", "sources": labels}) == ("t", labels)
    for bad in (["a\nb"], ["a\x00"], ["  "], [""]):
        assert result_store.split_answer({"text": "t", "sources": bad}) == ("t", [])


def test_rst_08_the_repo_is_the_source_of_keeplanes_own_answers():
    assert result_store.REPO_SOURCES == ["repo"]


def call(base, index, name, **arguments):
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
    ]
    sink = io.BytesIO()
    source = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode())
    knowledge_serve.serve(base, index, source, sink)
    result = json.loads(sink.getvalue())["result"]
    return result["isError"], result["content"][0]["text"]


@pytest.fixture
def knowledge(tmp_path, monkeypatch):
    base, index = tmp_path / "knowledge", tmp_path / "index"
    shutil.copytree(SAMPLE, base)
    shutil.copytree(INDEX, index)
    monkeypatch.syspath_prepend(str(TOOL_EXT))
    site = tmp_path / "toolsite"
    info = site / "src_tool_ext-0.0.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: src-tool-ext\nVersion: 0.0.0\n"
    )
    (info / "entry_points.txt").write_text(
        "[keeplane.knowledge_tools]\n"
        "a = sample_tool_ext_tools:SOURCED\n"
        "b = sample_tool_ext_tools:BAD_SOURCES\n"
        "c = sample_tool_ext_tools:NO_TEXT\n"
    )
    monkeypatch.syspath_prepend(str(site))
    importlib.invalidate_caches()
    return base, index


# RST-09 An extension question tool may return text with sources.
def test_rst_09_the_tool_server_takes_text_with_sources(knowledge, monkeypatch):
    base, index = knowledge
    error, text = call(base, index, "kb_sourced", text="q")
    assert (error, text) == (False, "sourced: q")
    server = knowledge_serve.Knowledge(base, index)
    try:
        both = ("sourced: q", ["alpha", "beta {env:HOME}"])
        assert (
            knowledge_serve.run_extension(server, server.extensions["kb_sourced"], "q")
            == both
        )
        assert (
            knowledge_serve.answer_question(server, "kb_sourced", "q")
            == both
        )
        text, sources = knowledge_serve.answer_question(
            server, "kb_overview", "overview"
        )
        assert sources == ["repo"] and text
    finally:
        server.close()


def test_rst_09_bad_sources_keep_the_text_and_no_text_is_an_error(knowledge):
    base, index = knowledge
    assert call(base, index, "kb_bad_sources", text="q") == (False, "kept text")
    error, text = call(base, index, "kb_no_text", text="q")
    assert error and "gave no text answer" in text


# RST-10 The context a factory is given: the server's address and a token callable.
def test_rst_10_a_factory_gets_the_server_and_a_token_callable(only):
    only("CONTEXT_FACTORY")
    tokens = iter(["first", "second"])
    result_store.configure("https://keeplane.example/", lambda: next(tokens))
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", [])
    context = importlib.import_module("sample_store_ext_store").CONTEXTS[-1]
    assert context.server_url == "https://keeplane.example"
    assert (context.token(), context.token()) == ("first", "second")
    assert "first" not in repr(context) and "second" not in repr(context)


def test_rst_10_a_failed_token_is_none_and_a_factory_without_one_still_works(only):
    only("FACTORY")
    result_store.configure("https://keeplane.example", lambda: 1 / 0)
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", [])
    context = result_store.StoreContext("https://k", lambda: 1 / 0)
    assert context.token() is None
    assert result_store.StoreContext("https://k", lambda: "").token() is None


def test_rst_10_with_no_context_configured_a_factory_gets_none(only):
    only("CONTEXT_FACTORY")
    assert result_store.send("keeplane_read", KEY, PROJECT, "x", [])
    assert importlib.import_module("sample_store_ext_store").CONTEXTS[-1] is None


# RST-11 A hit is neutralised and cut like any tool answer.
def test_rst_11_a_hit_is_made_safe_and_cut(only):
    only("HOSTILE")
    entry = result_store.fetch("keeplane_read", KEY, PROJECT)
    assert "{env:" not in entry["text"] and "{file:" not in entry["text"].lower()
    assert len(entry["text"]) <= result_store.OUTPUT_LIMIT + 60
    assert entry["text"].endswith(
        "[answer cut at %d characters]" % result_store.OUTPUT_LIMIT
    )


def test_rst_11_the_limit_is_the_tool_servers():
    assert result_store.OUTPUT_LIMIT == knowledge_serve.MAX_OUTPUT


# RST-12 The tool-result cache asks and feeds the store (read, search, question tools).
from tests.unit.test_cli_trim_and_recall import repo, serve  # noqa: E402,F401
from components.cli import result_cache  # noqa: E402

PROJECT_ID = "22222222-2222-2222-2222-222222222222"


class Recorder:
    def __init__(self, rows=None):
        self.rows = rows or {}
        self.calls = []

    def get(self, key, project_id):
        self.calls.append(("get", project_id))
        return self.rows.get(key)

    def put(self, key, project_id, answer_text, sources):
        self.calls.append(("put", project_id, answer_text, sources))


@pytest.fixture
def results(tmp_path):
    return tmp_path / "home" / "keeplane" / "results" / PROJECT_ID


@pytest.fixture
def recorder():
    store = Recorder()
    result_store._loaded["store"] = store
    return store


def test_rst_12_a_miss_asks_the_store_and_a_local_write_feeds_it(repo, results, recorder):
    [(error, first)] = serve(repo, results, ("read", {"path": "a.py"}))
    assert not error
    assert recorder.calls == [("get", PROJECT_ID), ("put", PROJECT_ID, first, ["repo"])]
    recorder.calls.clear()
    serve(repo, results, ("read", {"path": "a.py"}))
    assert recorder.calls == []  # a local hit asks no one
    [(_, found)] = serve(repo, results, ("search", {"pattern": "needle"}))
    assert [c[0] for c in recorder.calls] == ["get", "put"] and "needle" in found


def test_rst_12_a_store_hit_is_given_and_kept_locally(repo, results, recorder, tmp_path):
    serve(repo, results, ("read", {"path": "a.py"}))
    key = next(iter((results / "answers").iterdir())).name
    other = tmp_path / "home2" / "keeplane" / "results" / PROJECT_ID
    recorder.rows[key] = {"text": "from the store {env:HOME}", "sources": ["x"]}
    recorder.calls.clear()
    [(error, text)] = serve(repo, other, ("read", {"path": "a.py"}))
    assert not error and "from the store" in text and "{env:" not in text
    assert recorder.calls == [("get", PROJECT_ID)]  # nothing sent back
    assert (other / "answers" / key).exists()


def test_rst_12_recall_entries_never_reach_the_store(repo, results, recorder):
    cache = result_cache.Cache(results)
    name = cache.put_recall("old output")
    [(error, text)] = serve(repo, results, ("recall", {"id": name}))
    assert not error and "old output" in text
    assert recorder.calls == []


def test_rst_12_a_folder_that_is_not_a_projects_uses_no_store(repo, tmp_path, recorder):
    serve(repo, tmp_path / "cache" / "results" / "p1", ("read", {"path": "a.py"}))
    serve(repo, tmp_path / "keeplane" / "results" / "local", ("read", {"path": "a.py"}))
    assert recorder.calls == []


def test_rst_12_an_extension_answer_is_sent_with_its_own_sources(
    repo, results, recorder, knowledge
):
    base, index = knowledge
    [(error, text)] = serve(repo, results, ("kb_sourced", {"text": "q"}), base=base, index=index)
    assert not error and text == "sourced: q"
    assert recorder.calls[-1] == ("put", PROJECT_ID, "sourced: q", ["alpha", "beta {env:HOME}"])
    [(_, builtin)] = serve(
        repo, results, ("kb_overview", {"part": "overview"}), base=base, index=index
    )
    assert recorder.calls[-1][3] == ["repo"]


def test_rst_12_a_broken_store_changes_nothing_for_the_model(repo, results, only):
    only("FAILING")
    [(error, text)] = serve(repo, results, ("read", {"path": "a.py"}))
    assert not error and "alpha = 1" in text
