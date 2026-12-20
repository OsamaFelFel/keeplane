"""The closing note an installed package adds after a coding turn.

Cases: tests/unit/knowledge-turn-notes-cases.md (KTN-01 to KTN-14). The test-only
extension is tests/support/sample_note_ext/: its `.dist-info` folder registers
`report`, and tests write more `.dist-info` folders for the other cases.
"""

import importlib
import io
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from components.cli import (
    coding,
    knowledge_serve,
    knowledge_turn_notes,
    knowledge_turn_record,
)

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / "tests/fixtures/knowledge/sample"
INDEX = ROOT / "tests/fixtures/knowledge/index-sample"
EXT = ROOT / "tests/support/sample_note_ext"


def path_with(folder):
    """PYTHONPATH with ``folder`` first and no empty entry (an empty one means the cwd)."""
    old = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    return os.pathsep.join([folder, *old])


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
    monkeypatch.setenv("PYTHONPATH", path_with(str(EXT)))
    importlib.invalidate_caches()


@pytest.fixture
def more(tmp_path, monkeypatch, installed):
    """Register handlers of the test extension as {distribution name: object name}."""

    def add(handlers):
        site = tmp_path / "site"
        for number, (dist, handler) in enumerate(handlers.items()):
            info = site / ("%s-0.0.0.dist-info" % dist.replace("-", "_"))
            info.mkdir(parents=True, exist_ok=True)
            (info / "METADATA").write_text(
                "Metadata-Version: 2.1\nName: %s\nVersion: 0.0.0\n" % dist
            )
            (info / "entry_points.txt").write_text(
                "[keeplane.turn_notes]\nn%d = sample_note_ext_notes:%s\n"
                % (number, handler)
            )
        monkeypatch.syspath_prepend(str(site))
        monkeypatch.setenv("PYTHONPATH", path_with(str(site)))
        importlib.invalidate_caches()

    return add


@pytest.fixture
def only(monkeypatch):
    """Hide the sample extension's own registration (the `report` handler)."""
    real = knowledge_turn_notes.registered

    def registered():
        return [row for row in real() if row[0] != "sample-note-ext"]

    monkeypatch.setattr(knowledge_turn_notes, "registered", registered)


def collect(base, index, task="Fix it."):
    return knowledge_turn_notes.collect(base, index, task)


# KTN-01 The record of the turn's calls.
def test_ktn_01_record(tmp_path):
    folder = tmp_path / "idx"
    folder.mkdir()
    assert knowledge_turn_record.read_calls(folder) == []
    knowledge_turn_record.write_call(folder, "kb_uses", "OrderService")
    knowledge_turn_record.write_call(folder, "kb_touches", "orders")
    assert knowledge_turn_record.read_calls(folder) == [
        {"tool": "kb_uses", "argument": "OrderService"},
        {"tool": "kb_touches", "argument": "orders"},
    ]
    knowledge_turn_record.clear(folder)
    assert knowledge_turn_record.read_calls(folder) == []
    knowledge_turn_record.clear(folder)  # nothing to clear is fine
    # Damaged lines are skipped; a link in the record's place is not followed.
    (folder / knowledge_turn_record.RECORD).write_text(
        'garbage\n{"tool": 1}\n{"tool": "kb_uses", "argument": "A"}\n'
    )
    assert knowledge_turn_record.read_calls(folder) == [
        {"tool": "kb_uses", "argument": "A"}
    ]
    knowledge_turn_record.clear(folder)
    secret = tmp_path / "secret"
    secret.write_text('{"tool": "kb_uses", "argument": "leak"}\n')
    (folder / knowledge_turn_record.RECORD).symlink_to(secret)
    assert knowledge_turn_record.read_calls(folder) == []
    knowledge_turn_record.write_call(folder, "kb_uses", "more")
    assert secret.read_text() == '{"tool": "kb_uses", "argument": "leak"}\n'
    # No index folder: nothing is created.
    knowledge_turn_record.write_call(tmp_path / "missing", "kb_uses", "x")
    assert not (tmp_path / "missing").exists()


def test_ktn_01_the_tool_server_records_each_question(base, index):
    messages = b"".join(
        (
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": number,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                }
            )
            + "\n"
        ).encode()
        for number, (name, arguments) in enumerate(
            [
                ("kb_uses", {"target": "OrderService"}),
                ("kb_uses", {"target": ""}),  # refused: not recorded
                ("kb_overview", {"part": "overview"}),
            ]
        )
    )
    knowledge_serve.serve(base, index, io.BytesIO(messages), io.BytesIO())
    assert knowledge_turn_record.read_calls(index) == [
        {"tool": "kb_uses", "argument": "OrderService"},
        {"tool": "kb_overview", "argument": "overview"},
    ]


# KTN-02 A handler gets the task and the calls and its text gets a heading.
def test_ktn_02_handler_text_and_heading(base, index, installed):
    knowledge_turn_record.write_call(index, "kb_uses", "OrderService")
    text, warnings = collect(base, index, "Change expiry")
    assert warnings == []
    assert text == (
        "## Note from sample-note-ext\n"
        "task=Change expiry; asked=kb_uses(OrderService); index=index"
    )


# KTN-03 Nothing installed: nothing changes.
def test_ktn_03_nothing_installed(base, index, only):
    assert collect(base, index) == ("", [])


# KTN-04 A handler that raises, and another that works.
def test_ktn_04_exception_is_a_warning(base, index, more, only):
    more({"aaa-broken": "raises", "bbb-works": "report"})
    text, warnings = collect(base, index)
    assert text.startswith("## Note from bbb-works\n")
    assert warnings == [
        "Keeplane: the closing note from aaa-broken was skipped: it failed."
    ]
    assert "secret detail" not in "".join(warnings)


# KTN-05 A handler that sleeps is killed at the limit.
def test_ktn_05_timeout(base, index, more, only, monkeypatch):
    more({"slow": "sleeps"})
    monkeypatch.setattr(knowledge_turn_notes, "TIMEOUT", 1)
    start = time.monotonic()
    text, warnings = collect(base, index)
    assert time.monotonic() - start < 8
    assert text == ""
    assert warnings == [
        "Keeplane: the closing note from slow was skipped: it did not finish within 1 seconds."
    ]


def test_ktn_05_the_limit_is_ten_seconds():
    assert knowledge_turn_notes.TIMEOUT == 10


# KTN-06 What a handler prints is not its text.
def test_ktn_06_printing_stays_off_the_text(base, index, more, only):
    more({"noisy": "prints"})
    text, warnings = collect(base, index)
    assert text == "## Note from noisy\nprinted" and warnings == []


# KTN-07 6,000 characters shared, cut with a count; three handlers at most.
def test_ktn_07_budget_and_count(base, index, more, only):
    more({"aaa": "big", "bbb": "report"})
    text, warnings = collect(base, index)
    first = text.split("\n\n## Note from")[0]
    assert first.count("x") == 6000
    assert first.endswith("[cut: 14000 more characters]")
    assert warnings == [
        "Keeplane: the closing note from bbb was left out: the 6,000 characters "
        "were used (%d characters)." % len("task=Fix it.; asked=nothing; index=index")
    ]


def test_ktn_07_three_handlers_at_most(base, index, more, only):
    more({"d1": "report", "d2": "report", "d3": "report", "d4": "report"})
    text, warnings = collect(base, index)
    assert text.count("## Note from") == 3 and "d4" not in text
    assert warnings == [
        "Keeplane: the closing note from d4 was skipped: at most 3 are used."
    ]


# KTN-08 Safe text: neutralised answer, neutralised and cut name.
def test_ktn_08_neutralised(base, index, more, only):
    more({"a" * 50 + "{env:HOME}" + "z" * 40: "unsafe"})
    text, _ = collect(base, index)
    heading, body = text.split("\n", 1)
    assert "{env:" not in text and "{file:" not in text
    assert "{ env:HOME}" in body and "{ file:/etc/passwd}" in body
    assert len(heading) == len("## Note from ") + 60
    assert knowledge_turn_notes.shown_name("x\ny") == "x y"


# KTN-09 Not text, or blank: nothing is added.
def test_ktn_09_not_text_and_blank(base, index, more, only):
    more({"a-num": "not_text", "b-blank": "empty"})
    text, warnings = collect(base, index)
    assert text == ""
    assert warnings == ["Keeplane: the closing note from a-num was skipped: it failed."]


# KTN-10 Both entry-point forms (a list on Python 3.9, a selector later).
class Point:
    def __init__(self, group, name="n", value="m:f"):
        self.group, self.name, self.value = group, name, value


class Dist:
    def __init__(self, name, points):
        self.metadata = {"Name": name}
        self.entry_points = points


class Selectable(list):
    def select(self, group):
        return [p for p in self if p.group == group]


@pytest.mark.parametrize("form", [list, Selectable])
def test_ktn_10_both_forms(monkeypatch, form):
    points = form(
        [
            Point("other.group"),
            Point(knowledge_turn_notes.GROUP, "b"),
            Point(knowledge_turn_notes.GROUP, "a"),
        ]
    )
    monkeypatch.setattr(
        knowledge_turn_notes.metadata,
        "distributions",
        lambda: [Dist("zed", points), Dist("alpha", points), Dist("none", form([]))],
    )
    rows = knowledge_turn_notes.registered()
    assert [(name, point.name) for name, point in rows] == [
        ("alpha", "a"),
        ("zed", "a"),
    ]


def test_ktn_10_a_broken_installation_is_a_warning(base, index, monkeypatch):
    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(knowledge_turn_notes, "registered", broken)
    text, warnings = collect(base, index)
    assert text == "" and len(warnings) == 1 and "boom" not in warnings[0]


# KTN-11 The note goes into the model's answer.
def test_ktn_11_added_to_the_answer():
    add = knowledge_turn_notes.add_to_answer
    events = (
        json.dumps({"type": "text", "part": {"text": "first"}})
        + "\n"
        + json.dumps({"type": "text", "part": {"text": "done.  "}})
        + "\n"
        + json.dumps({"type": "step", "part": {}})
        + "\n"
    )
    lines = add(events, "## Note\nbody").splitlines()
    assert [json.loads(line).get("part", {}).get("text") for line in lines] == [
        "first",
        "done.\n\n## Note\nbody",
        None,
    ]
    # No text event: one is added. No events at all: plain text is extended.
    only_step = json.dumps({"type": "step"}) + "\n"
    last = json.loads(add(only_step, "N").splitlines()[-1])
    assert last == {"type": "text", "part": {"type": "text", "text": "N"}}
    assert add("answer", "N") == "answer\nN\n"


# KTN-12 `keeplane code` clears the record, adds the note and survives failures.
class Profile:
    class credential:
        issuer = "https://k.test"
        access_token = "tok-a"
        refresh_token = "tok-r"
        actor_id = "u1"
        gateway = "https://gw.test/v1"

    def load(self):
        return self.credential


def drive(monkeypatch, tmp_path, base, index, turn):
    """Run coding.run with the server steps stood in; ``turn`` stands for the runtime."""
    import contextlib

    @contextlib.contextmanager
    def opened(path):
        yield Profile()

    monkeypatch.setattr(coding.knowledge_access, "find", lambda d, g=None: base)
    monkeypatch.setattr(
        coding.knowledge_access, "index_folder", lambda d, i=None: index
    )
    monkeypatch.setattr(coding.knowledge_access, "freshness", lambda *a: None)
    monkeypatch.setattr(coding, "find_runtime", lambda b: "runtime")
    monkeypatch.setattr(coding, "opened", opened)
    monkeypatch.setattr(coding, "account", lambda i, t: {"id": "u1"})
    monkeypatch.setattr(coding, "register", lambda *a: None)
    monkeypatch.setattr(coding, "models", lambda *a: {"models": [{"id": "coder"}]})
    monkeypatch.setattr(coding, "chosen_model", lambda i, p, m, c, r: m)
    monkeypatch.setattr(coding, "turn_cache_adapter", lambda *a: (False, "other"))
    monkeypatch.setattr(
        coding, "server_caching_settings", lambda *a: {"ceilings": {}, "organisation": None}
    )
    monkeypatch.setattr(coding.usage, "report_turn", lambda *a, **k: "")
    monkeypatch.setattr(
        coding.project_identity,
        "resolve",
        lambda d, p, n: type("P", (), {"id": "p1", "name": "n"})(),
    )
    monkeypatch.setattr(coding.opencode_adapter, "run", turn)
    notices = []
    work = tmp_path / "repo"
    work.mkdir(exist_ok=True)
    return notices, lambda: coding.run(
        tmp_path / "profile",
        None,
        None,
        "coder",
        None,
        work,
        None,
        "Change expiry",
        notify=notices.append,
    )


def test_ktn_12_code_adds_the_note(tmp_path, monkeypatch, base, index, installed):
    knowledge_turn_record.write_call(index, "kb_uses", "STALE")  # an earlier turn

    def turn(*args, **kwargs):
        assert knowledge_turn_record.read_calls(index) == []  # cleared at the start
        knowledge_turn_record.write_call(index, "kb_locate", "expiry")
        return subprocess.CompletedProcess(
            args,
            0,
            json.dumps({"type": "text", "part": {"text": "The answer."}}) + "\n",
            "",
        )

    _notices, start = drive(monkeypatch, tmp_path, base, index, turn)
    result = start()
    [event] = [json.loads(line) for line in result.stdout.splitlines()]
    assert event["part"]["text"] == (
        "The answer.\n\n## Note from sample-note-ext\n"
        "task=Change expiry; asked=kb_locate(expiry); index=index"
    )


def test_ktn_12_a_failed_turn_gets_the_note_too(
    tmp_path, monkeypatch, base, index, installed
):
    def turn(*args, **kwargs):
        return subprocess.CompletedProcess(args, 1, "", "runtime failed\n")

    _notices, start = drive(monkeypatch, tmp_path, base, index, turn)
    result = start()
    assert result.returncode == 1
    assert "## Note from sample-note-ext" in result.stdout


def test_ktn_12_a_timed_out_turn_gets_the_usage_report_and_the_note(
    tmp_path, monkeypatch, base, index, installed
):
    reports = []

    def turn(*args, **kwargs):
        error = subprocess.TimeoutExpired("runtime", 1)
        error.output = "partial tok-a events\n"
        error.usage = {"coder": {"requests": 2}}
        raise error

    notices, start = drive(monkeypatch, tmp_path, base, index, turn)

    def report(issuer, project, token, counts, timed_out=False, **more):
        reports.append((counts, timed_out))
        return "usage may be low\n"

    monkeypatch.setattr(coding.usage, "report_turn", report)
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        start()
    assert reports == [({"coder": {"requests": 2}}, True)]
    assert "usage may be low" in notices
    assert caught.value.output == "partial [redacted] events\n"
    assert "## Note from sample-note-ext" in caught.value.keeplane_notes


def test_ktn_12_main_prints_output_then_notes_then_the_message(monkeypatch, capsys):
    from components.cli import keeplane

    error = subprocess.TimeoutExpired("runtime", 1)
    error.output = "PARTIAL\n"
    error.keeplane_notes = "NOTE"
    monkeypatch.setattr(
        keeplane.coding, "run", lambda *a, **k: (_ for _ in ()).throw(error)
    )
    monkeypatch.setattr(
        keeplane, "repo_project", lambda *a, **k: ("p", "n"), raising=False
    )
    monkeypatch.setattr(keeplane.sign_in_again, "signed_in", lambda profile: True)
    monkeypatch.setattr(keeplane, "profile_path", lambda *a, **k: "profile")
    monkeypatch.setattr(keeplane.sys, "argv", ["keeplane", "code", "do it"])
    status = keeplane.main()
    captured = capsys.readouterr()
    assert status == 124
    assert captured.out == "PARTIAL\nNOTE\n"
    assert "timed out" in captured.err


def test_ktn_12_a_broken_handler_never_fails_the_turn(
    tmp_path, monkeypatch, base, index, more, only
):
    more({"broken": "raises"})

    def turn(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "ok\n", "")

    notices, start = drive(monkeypatch, tmp_path, base, index, turn)
    result = start()
    assert result.returncode == 0 and result.stdout == "ok\n"
    assert notices == ["Keeplane: the closing note from broken was skipped: it failed."]


def test_ktn_12_nothing_installed_changes_nothing(
    tmp_path, monkeypatch, base, index, only
):
    def turn(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "ok\n", "")

    notices, start = drive(monkeypatch, tmp_path, base, index, turn)
    result = start()
    assert result.stdout == "ok\n" and notices == []


# KTN-13 A file that shares a name with a standard module is not imported by the child,
# whether it sits in the repo's folder or in the child's own starting folder.
def test_ktn_13_a_repo_file_is_not_imported_by_the_child(
    base, index, more, only, tmp_path, monkeypatch
):
    more({"safe": "report"})
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = tmp_path / "ran"
    plant(repo, marker)
    monkeypatch.chdir(repo)
    text, warnings = collect(base, index)
    assert text.startswith("## Note from safe\n") and warnings == []
    assert not marker.exists()


def plant(folder, marker):
    for name in ("json", "pathlib", "importlib"):
        (folder / (name + ".py")).write_text(
            "open(%r, 'w').write('x')\nraise ImportError\n" % str(marker)
        )


def test_ktn_13_the_start_folder_is_off_the_module_path(
    base, index, more, only, tmp_path, monkeypatch
):
    """Plant the modules in the folder the child starts in: only dropping the empty
    path entry keeps them out (PYTHONPATH here has no empty entry)."""
    more({"safe": "report"})
    start = tmp_path / "start"
    start.mkdir()
    marker = tmp_path / "ran"
    plant(start, marker)

    class Planted:
        def __enter__(self):
            return str(start)

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(knowledge_turn_notes.tempfile, "TemporaryDirectory", Planted)
    text, warnings = collect(base, index)
    assert text.startswith("## Note from safe\n") and warnings == []
    assert not marker.exists()
    monkeypatch.setattr(
        knowledge_turn_notes,
        "CHILD",
        knowledge_turn_notes.CHILD.replace(
            'if sys.path and sys.path[0] in ("", "."):', "if 0:"
        ),
    )
    _, warnings = collect(base, index)
    assert (
        marker.exists() and warnings
    )  # without the line the planted module is imported


# KTN-14 An index folder that is not there (an index not built yet): the handler still
# runs, with no calls.
def test_ktn_14_a_missing_index_folder(base, tmp_path, installed):
    text, warnings = collect(base, tmp_path / "not-built")
    assert warnings == []
    assert (
        text
        == "## Note from sample-note-ext\ntask=Fix it.; asked=nothing; index=not-built"
    )
