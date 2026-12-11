"""Extension question tools added by an installed package.

Cases: tests/unit/knowledge-tools-cases.md (KNX-01 to KNX-13). The test-only
extension is tests/support/sample_tool_ext/; its `.dist-info` folder registers
`kb_echo`, and tests write more `.dist-info` folders for the other cases.
"""

import importlib
import io
import json
import os
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from components.cli import (
    knowledge_access,
    knowledge_index,
    knowledge_serve,
    knowledge_tools,
)

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests/fixtures/knowledge/sample"
INDEX = ROOT / "tests/fixtures/knowledge/index-sample"
EXT = ROOT / "tests/support/sample_tool_ext"
BUILT_IN = (
    "kb_uses",
    "kb_entry_points",
    "kb_tests_for",
    "kb_touches",
    "kb_changes_with",
    "kb_locate",
    "kb_overview",
)


@pytest.fixture
def base(tmp_path):
    folder = tmp_path / "knowledge"
    shutil.copytree(SAMPLE, folder)
    return folder


@pytest.fixture
def index(tmp_path):
    folder = tmp_path / "index"
    shutil.copytree(INDEX, folder)
    return folder


@pytest.fixture
def installed(monkeypatch):
    monkeypatch.syspath_prepend(str(EXT))
    importlib.invalidate_caches()


@pytest.fixture
def more(tmp_path, monkeypatch, installed):
    """Register more objects of the test extension, as {entry name: object name}."""

    def add(points):
        site = tmp_path / "site"
        info = site / "more_tool_ext-0.0.0.dist-info"
        info.mkdir(parents=True, exist_ok=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: more-tool-ext\nVersion: 0.0.0\n"
        )
        rows = "".join(
            "%s = sample_tool_ext_tools:%s\n" % pair for pair in points.items()
        )
        (info / "entry_points.txt").write_text("[keeplane.knowledge_tools]\n" + rows)
        monkeypatch.syspath_prepend(str(site))
        importlib.invalidate_caches()

    return add


def names(tools):
    return [row.name for row in tools]


def call(base, index, name, **arguments):
    sink = io.BytesIO()
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    source = io.BytesIO((json.dumps(request) + "\n").encode())
    assert knowledge_serve.serve(base, index, source, sink) == 0
    result = json.loads(sink.getvalue())["result"]
    return result["isError"], result["content"][0]["text"]


def listed(base, index):
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    sink = io.BytesIO()
    source = io.BytesIO((json.dumps(request) + "\n").encode())
    knowledge_serve.serve(base, index, source, sink)
    return json.loads(sink.getvalue())["result"]["tools"]


# KNX-01 Listed and answered.
def test_knx_01_the_tool_is_listed_and_answered(base, index, installed):
    tools = listed(base, index)
    assert [row["name"] for row in tools] == list(BUILT_IN) + ["kb_echo"]
    echo = tools[-1]
    assert echo["annotations"] == knowledge_serve.TOOLS[0]["annotations"]
    assert echo["annotations"]["readOnlyHint"] is True
    assert echo["inputSchema"]["required"] == ["text"]
    assert echo["inputSchema"]["additionalProperties"] is False
    # The ask-first line belongs to the built-in tools only.
    assert echo["description"] == "Echoes the question."
    assert call(base, index, "kb_echo", text="hello") == (
        False,
        "echo: hello (index index)",
    )
    # The same argument checks as the built-in tools.
    error, text = call(base, index, "kb_echo", text="")
    assert error and "needs one piece of text" in text
    error, _ = call(base, index, "kb_echo", other="x")
    assert error


# KNX-02 The note: one line for each extension tool, apart from the budget.
def test_knx_02_the_note_has_a_line_for_each_extension_tool(base, installed):
    plain = knowledge_access.note(base, tools=True, extensions=[])
    text = knowledge_access.note(base, tools=True)
    line = "- keeplane_kb_echo(text): Echoes the question.\n"
    assert line in text
    assert text == plain.replace(
        knowledge_access.ASK_FIRST, line + knowledge_access.ASK_FIRST
    )
    assert len(plain) <= 1200
    # Not in the note without the tools.
    assert "kb_echo" not in knowledge_access.note(base, tools=False)


# KNX-03 Registrations that break a rule are dropped with a warning naming them.
@pytest.mark.parametrize(
    "point, reason",
    [
        ("BAD_NAME", "name must match"),
        ("CLASH", "already used"),
        ("LONG_DESCRIPTION", "at most 200 characters"),
        ("NO_SUCH_OBJECT", "did not load"),
    ],
)
def test_knx_03_a_bad_registration_is_dropped(point, reason, more, capsys):
    more({"zz_bad": point})
    assert names(knowledge_tools.load(knowledge_access.TOOLS)) == ["kb_echo"]
    err = capsys.readouterr().err
    assert "zz_bad" in err and reason in err


def test_knx_03_a_broken_registration_never_crashes(more, capsys):
    more({"aa_missing": "NO_SUCH_OBJECT"})
    assert names(knowledge_tools.load(knowledge_access.TOOLS)) == ["kb_echo"]
    assert "aa_missing" in capsys.readouterr().err


def test_knx_03_a_description_that_grows_when_neutralised_is_checked_after(
    more, monkeypatch
):
    module = importlib.import_module("sample_tool_ext_tools")
    # Neutralising adds one character for each expansion sequence: 197 characters
    # become 198 and fit; 29 sequences of 7 characters (203) become 232 and do not.
    fits = module.Tool("kb_fits", module.echo, "a" * 190 + "{env:x}")
    over = module.Tool("kb_over", module.echo, "{env:a}" * 29)
    monkeypatch.setattr(module, "FITS", fits, raising=False)
    monkeypatch.setattr(module, "OVER", over, raising=False)
    more({"b_fits": "FITS", "c_over": "OVER"})
    assert names(knowledge_tools.load(knowledge_access.TOOLS)) == ["kb_fits", "kb_echo"]


# KNX-04 At most five extension tools.
def test_knx_04_a_sixth_tool_is_dropped(more, monkeypatch, capsys):
    module = importlib.import_module("sample_tool_ext_tools")
    points = {}
    for number in range(5):
        tool = module.Tool("kb_extra_%d" % number, module.echo)
        monkeypatch.setattr(module, "EXTRA_%d" % number, tool, raising=False)
        points["extra_%d" % number] = "EXTRA_%d" % number
    more(points)
    loaded = names(knowledge_tools.load(knowledge_access.TOOLS))
    assert len(loaded) == 5
    assert "kb_echo" in loaded and "kb_extra_4" not in loaded
    assert "extra_4" in capsys.readouterr().err
    note = knowledge_access.note(Path("unused"), tools=True)
    assert note.count("- keeplane_kb_") == 7 + 5


def test_knx_04_two_tools_with_one_name_keep_the_first(more, capsys):
    more({"a_dup": "ECHO"})
    assert names(knowledge_tools.load(knowledge_access.TOOLS)) == ["kb_echo"]
    assert "already used" in capsys.readouterr().err


# KNX-05 A handler that raises is an error answer, and the server keeps answering.
def test_knx_05_a_handler_that_raises_is_an_error_answer(base, index, more):
    more({"raises": "RAISES"})
    error, text = call(base, index, "kb_raises", text="x")
    assert error and "kb_raises failed (RuntimeError)" in text
    assert "secret detail" not in text
    assert call(base, index, "kb_echo", text="again")[0] is False


# KNX-06 A handler that prints leaves standard output alone.
def test_knx_06_a_handler_that_prints_sends_nothing_to_stdout(
    base, index, more, capsys
):
    more({"prints": "PRINTS"})
    capsys.readouterr()
    before = sys.stdout
    assert call(base, index, "kb_prints", text="x") == (False, "printed")
    out, err = capsys.readouterr()
    assert out == "" and "NOISE ON STDOUT" in err
    assert sys.stdout is before


# KNX-07 A handler that sleeps hits the timeout.
def test_knx_07_a_slow_handler_times_out(base, index, more, monkeypatch, capsys):
    more({"sleeps": "SLEEPS"})
    monkeypatch.setattr(knowledge_serve, "TIMEOUT", 0.2)
    monkeypatch.setattr(sys, "stdout", sys.stdout)  # restored after the test
    error, text = call(base, index, "kb_sleeps", text="x")
    assert error and "timed out" in text


# KNX-08 The output limit and neutralisation apply.
def test_knx_08_output_is_limited_and_neutralised(base, index, more):
    more({"long": "LONG", "unsafe": "UNSAFE", "nottext": "NOT_TEXT"})
    error, text = call(base, index, "kb_long", text="x")
    assert not error and len(text) <= knowledge_serve.MAX_OUTPUT + 60
    assert "[answer cut at 8000 characters]" in text
    error, text = call(base, index, "kb_unsafe", text="x")
    assert text == "see { env:HOME} and { FILE:/etc/passwd}"
    assert not knowledge_access.SUBSTITUTION.search(text)
    error, text = call(base, index, "kb_not_text", text="x")
    assert error and "no text answer" in text
    # The listed description and the note line are neutralised too.
    row = [r for r in listed(base, index) if r["name"] == "kb_unsafe"][0]
    assert not knowledge_access.SUBSTITUTION.search(row["description"])
    note = knowledge_access.note(Path("unused"), tools=True)
    assert not knowledge_access.SUBSTITUTION.search(note)
    assert "README.md starts" not in note


# KNX-09 With no extension installed, nothing changes.
def test_knx_09_nothing_installed_nothing_changes(base, index):
    assert knowledge_tools.load(knowledge_access.TOOLS) == []
    assert [row["name"] for row in listed(base, index)] == list(BUILT_IN)
    assert knowledge_access.note(base, tools=True) == knowledge_access.note(
        base, tools=True, extensions=[]
    )
    assert "kb_echo" not in knowledge_access.note(base, tools=True)


def test_knx_09_an_unknown_tool_is_still_a_protocol_error(base, index):
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "kb_echo", "arguments": {"text": "x"}},
    }
    sink = io.BytesIO()
    source = io.BytesIO((json.dumps(request) + "\n").encode())
    knowledge_serve.serve(base, index, source, sink)
    assert json.loads(sink.getvalue())["error"]["code"] == -32602


# KNX-10 Both entry-point forms are read (Python 3.9 gives a dict).
def test_knx_10_the_dict_form_of_python_3_9_is_read(installed, monkeypatch):
    real = metadata.entry_points()
    chosen = list(
        real.select(group="keeplane.knowledge_tools")
        if hasattr(real, "select")
        else real.get("keeplane.knowledge_tools", ())
    )
    assert chosen
    monkeypatch.setattr(
        knowledge_tools.metadata,
        "entry_points",
        lambda: {"keeplane.knowledge_tools": chosen, "other": []},
    )
    assert names(knowledge_tools.load(knowledge_access.TOOLS)) == ["kb_echo"]


# KNX-11 The extensions folder beside the index survives a rebuild and is given to the handler.
def test_knx_11_a_rebuild_keeps_the_extensions_folder(tmp_path, more, base, index):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path / "r")], check=True)
    repo = tmp_path / "r"
    (repo / "a.py").write_text("def f():\n    return 1\n")
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "PATH": os.environ["PATH"],
    }
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "first"], check=True, env=env
    )
    out = tmp_path / "out"
    knowledge_index.build_index(repo, "HEAD", out)
    folder = out / "extensions" / "sub"
    folder.mkdir(parents=True)
    (out / "extensions" / "data.txt").write_text("kept")
    (folder / "deep.txt").write_text("deep")
    knowledge_index.build_index(repo, "HEAD", out)
    assert (out / "extensions" / "data.txt").read_text() == "kept"
    assert (folder / "deep.txt").read_text() == "deep"
    # A handler reads it through the index folder it is given.
    more({"readdata": "READ"})
    assert call(base, out, "kb_read_data", text="data.txt") == (False, "kept")


# KNX-12 A real server process lists the tool and keeps standard output to JSON-RPC.
def test_knx_12_a_real_process_serves_the_extension(base, index):
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "kb_echo", "arguments": {"text": "hi"}},
    }
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / "components/cli/keeplane.py"),
            "knowledge",
            "serve",
            "--knowledge",
            str(base),
            "--index",
            str(index),
        ],
        input=(json.dumps(request) + "\n").encode(),
        capture_output=True,
        env={"PYTHONPATH": str(EXT), "PATH": os.environ["PATH"]},
        timeout=60,
    )
    assert done.returncode == 0 and done.stderr == b""
    [reply] = [json.loads(line) for line in done.stdout.splitlines()]
    assert reply["result"]["content"][0]["text"] == "echo: hi (index index)"


# KNX-13 Nothing an extension writes to standard output reaches the channel.
def test_knx_13_output_at_import_and_in_a_handler_stays_off_the_channel(
    tmp_path, base, index
):
    info = tmp_path / "site" / "noisy_ext-0.0.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: noisy-ext\nVersion: 0.0.0\n"
    )
    (info / "entry_points.txt").write_text(
        "[keeplane.knowledge_tools]\nnoisy = sample_tool_ext_noisy:TOOL\n"
    )
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "kb_noisy", "arguments": {"text": "x"}},
        },
        {"jsonrpc": "2.0", "id": 3, "method": "ping"},
    ]
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / "components/cli/keeplane.py"),
            "knowledge",
            "serve",
            "--knowledge",
            str(base),
            "--index",
            str(index),
        ],
        input="".join(json.dumps(r) + "\n" for r in requests).encode(),
        capture_output=True,
        env={
            "PYTHONPATH": os.pathsep.join([str(EXT), str(tmp_path / "site")]),
            "PATH": os.environ["PATH"],
        },
        timeout=60,
    )
    assert done.returncode == 0
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert "kb_noisy" in [t["name"] for t in replies[0]["result"]["tools"]]
    assert replies[1]["result"]["content"][0]["text"] == "quiet"
    for text in ("NOISE", "RAW WRITE"):
        assert text.encode() not in done.stdout
    for text in (
        b"NOISE AT IMPORT",
        b"RAW WRITE AT IMPORT",
        b"NOISE IN HANDLER",
        b"RAW WRITE IN HANDLER",
    ):
        assert text in done.stderr
