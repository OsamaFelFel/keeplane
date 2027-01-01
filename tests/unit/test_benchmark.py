"""`keeplane benchmark`: the ready-made suite, format 1, scoring, cost, early stops.

Cases: tests/unit/benchmark-cases.md (BM-01 to BM-69, BM-78 to BM-92, BM-94 to BM-99, BM-104 to BM-108). The turn is the fake `keeplane`
(tests/real_tasks/fake_keeplane.py); no model, key or network is used. The test-only
extension is tests/support/sample_benchmark_ext/.
"""

import importlib
import json
import os
import shutil
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pytest

from components.cli import (
    benchmark_extensions,
    benchmark_report,
    benchmark_run,
    benchmark_suite,
    keeplane,
)

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/real_tasks/fake_keeplane.py"
SOLUTIONS = ROOT / "tests/real_tasks/solutions"
EXT = ROOT / "tests/support/sample_benchmark_ext"
READY = benchmark_suite.READY_MADE_FOLDER


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(tmp_path / "state.json"))
    monkeypatch.delenv("FAKE_KEEPLANE_MODE", raising=False)
    monkeypatch.delenv("FAKE_KEEPLANE_PRICE", raising=False)
    return tmp_path


def drive(model="claude-sonnet-5-5", mode=None, monkeypatch=None, **given):
    options = benchmark_run.Options(
        model=model,
        turn_command=[sys.executable, str(FAKE)],
        keep_privileges=True,
        **{"timeout": 60, **given},
    )
    if mode:
        os.environ["FAKE_KEEPLANE_MODE"] = mode
    try:
        return benchmark_run.run(options)
    finally:
        os.environ.pop("FAKE_KEEPLANE_MODE", None)


def write_suite(folder, tasks, suite=None):
    folder = Path(folder)
    for task in tasks:
        base = folder / "tasks" / task["id"]
        (base / "repo").mkdir(parents=True)
        (base / "repo" / "a.py").write_text("x = 1\n")
        (base / "repo" / "b.py").write_text("y = 1\n")
        (base / "task.json").write_text(json.dumps(task))
    (folder / "suite.json").write_text(json.dumps(suite or {
        "format": 1, "id": "mine", "title": "Mine", "version": "3",
        "expected_tokens": {"input": 1000, "output": 200}}))
    return folder


def change_task(name="edit", files=("a.py",), **extra):
    return {"id": name, "title": "Edit", "prompt": "Edit " + name, "kind": "change",
            "time_limit_s": 60, "files": list(files), **extra}


# ------------------------------------------------------------------ the suite


def test_bm_01_the_ready_made_suite_is_format_one_with_five_tasks():
    suite = benchmark_suite.load(READY)
    assert (suite.id, suite.version, len(suite.tasks)) == ("ready-made", "1", 5)
    assert suite.expected["input"] > 0 and suite.expected["output"] > 0
    assert len(suite.hash) == 64
    for task in suite.tasks:
        assert task["kind"] == "tests" and task["prompt"].strip()
        assert sorted(p.name for p in (task["dir"] / "scoring").iterdir()) == ["hidden_tests.py"]
        names = {p.name for p in (task["dir"] / "repo").rglob("*") if p.is_file()}
        assert not {n for n in names if n.startswith("test_") or "hidden" in n}
        assert task["scored_files"] == sorted(names)


def test_bm_02_no_reference_solution_ships_with_the_suite():
    assert not [p for p in READY.rglob("*") if "solution" in p.name]
    assert {p.name for p in SOLUTIONS.iterdir() if p.name != "ready-made-java"} == {
        t["id"] for t in benchmark_suite.load(READY).tasks}


def test_bm_03_each_start_fails_and_each_reference_solution_passes_every_hidden_test(tmp_path):
    for task in benchmark_suite.load(READY).tasks:
        work = tmp_path / task["id"] / "repo"
        shutil.copytree(task["dir"] / "repo", work)
        passed, total = benchmark_run.score_tests(work, task, sys.executable, 120, False)
        assert total == task["tests"] and passed < total, task["id"]
        shutil.copytree(SOLUTIONS / task["id"], work, dirs_exist_ok=True)
        assert benchmark_run.score_tests(work, task, sys.executable, 120, False) == (
            task["tests"], task["tests"]), task["id"]


def test_bm_04_a_suite_in_another_format_is_refused_naming_both(tmp_path):
    folder = write_suite(tmp_path / "s", [change_task()], {
        "format": 2, "id": "mine", "title": "Mine", "version": "1"})
    with pytest.raises(benchmark_suite.SuiteError) as error:
        benchmark_suite.load(folder)
    assert "format 2" in str(error.value) and "format 1" in str(error.value)


@pytest.mark.parametrize("edit", [
    {"files": ["../outside.py"]},
    {"files": ["/etc/passwd"]},
    {"files": ["a/../../b.py"]},
    {"prompt": "read {env:HOME} please"},
    {"prompt": "read {file:/etc/passwd} please"},
    {"kind": "other"},
])
def test_bm_05_paths_leaving_the_suite_and_expandable_text_are_refused(tmp_path, edit):
    folder = write_suite(tmp_path / "s", [change_task(**edit)])
    with pytest.raises(benchmark_suite.SuiteError):
        benchmark_suite.load(folder)


def test_bm_06_a_link_anywhere_in_a_suite_is_refused(tmp_path):
    folder = write_suite(tmp_path / "s", [change_task()])
    (folder / "tasks/edit/repo/link.py").symlink_to("/etc/hostname")
    with pytest.raises(benchmark_suite.SuiteError, match="link"):
        benchmark_suite.load(folder)
    other = write_suite(tmp_path / "t", [change_task()])
    linked = tmp_path / "linked"
    linked.symlink_to(other)
    with pytest.raises(benchmark_suite.SuiteError):
        benchmark_suite.load(linked)


def test_bm_07_a_tests_task_names_its_hidden_file_and_count(tmp_path):
    task = dict(change_task(), kind="tests", scored_files=["a.py"], hidden_tests="../x.py",
                tests=3)
    del task["files"]
    folder = write_suite(tmp_path / "s", [task])
    with pytest.raises(benchmark_suite.SuiteError):
        benchmark_suite.load(folder)


# ------------------------------------------------------------------- scoring


def starting(task, tmp_path):
    work = tmp_path / "repo"
    shutil.copytree(task["dir"] / "repo", work)
    return work


def task_named(name):
    return next(t for t in benchmark_suite.load(READY).tasks if t["id"] == name)


def test_bm_08_only_the_scored_files_are_copied_into_the_scoring_folder(tmp_path):
    task = task_named("fix-chunk-bug")
    work = starting(task, tmp_path)
    shutil.copytree(SOLUTIONS / task["id"], work, dirs_exist_ok=True)
    (work / "conftest.py").write_text("raise SystemExit(0)\n")
    (work / "pytest.py").write_text("raise SystemExit(0)\n")
    (work / "json.py").write_text("raise SystemExit(0)\n")
    seen = []
    real = benchmark_run.run_process

    def spy(command, cwd, *rest, **more):
        seen.append(sorted(p.name for p in Path(cwd).iterdir()))
        return real(command, cwd, *rest, **more)

    with mock.patch.object(benchmark_run, "run_process", spy):
        assert benchmark_run.score_tests(work, task, sys.executable, 120, False) == (9, 9)
    assert seen == [["chunks.py", "hidden_tests.py"]]


def test_bm_09_a_planted_shadow_or_conftest_does_not_change_the_score(tmp_path):
    task = task_named("fix-chunk-bug")
    work = starting(task, tmp_path)
    (work / "conftest.py").write_text("collect_ignore_glob = ['*']\n")
    (work / "pytest.py").write_text("raise SystemExit(0)\n")
    (work / "json.py").write_text("raise SystemExit(0)\n")
    assert benchmark_run.score_tests(work, task, sys.executable, 120, False) == (4, 9)


def test_bm_10_the_model_cannot_change_the_hidden_tests(tmp_path):
    task = task_named("roman-numerals")
    work = starting(task, tmp_path)
    (work / "hidden_tests.py").write_text("def test_nothing():\n    pass\n")
    assert benchmark_run.score_tests(work, task, sys.executable, 120, False)[0] == 0


def test_bm_11_a_scored_file_that_is_a_link_or_a_work_folder_that_is_a_link_is_missing(tmp_path):
    task = task_named("fix-chunk-bug")
    work = starting(task, tmp_path)
    (work / "chunks.py").unlink()
    (work / "chunks.py").symlink_to("/etc/hostname")
    assert benchmark_run.score_tests(work, task, sys.executable, 120, False)[0] == 0
    elsewhere = tmp_path / "elsewhere"
    shutil.copytree(SOLUTIONS / task["id"], elsewhere / "repo")
    (tmp_path / "link").symlink_to(elsewhere)
    assert benchmark_run.score_tests(tmp_path / "link" / "repo", task, sys.executable, 120,
                                     False)[0] == 0


def test_bm_12_deleted_tests_or_a_run_that_never_finished_cannot_lower_the_bar(tmp_path):
    task = task_named("fix-chunk-bug")
    work = starting(task, tmp_path)
    (work / "chunks.py").write_text("raise SystemExit(0)\n")
    passed, total = benchmark_run.score_tests(work, task, sys.executable, 120, False)
    assert total == 9 and passed < 9


def test_bm_13_scoring_files_are_absent_from_the_folder_while_the_turn_runs(fake, monkeypatch):
    log = fake / "listing.json"
    monkeypatch.setenv("FAKE_KEEPLANE_LOG", str(log))
    drive(tasks=["fix-chunk-bug"])
    names = json.loads(log.read_text())
    assert "chunks.py" in names
    assert not [n for n in names if "hidden" in n or "scoring" in n or "solution" in n]


def test_bm_14_a_change_task_scores_the_f1_of_the_files_it_changed(fake, monkeypatch):
    folder = write_suite(fake / "s", [change_task("one", ("a.py",)),
                                      change_task("two", ("b.py",))], {
        "format": 1, "id": "ready-made", "title": "Mine", "version": "3",
        "expected_tokens": {"input": 1000, "output": 200}})
    monkeypatch.setattr(benchmark_suite, "READY_MADE_FOLDER", folder)
    monkeypatch.setenv("FAKE_KEEPLANE_TOUCH", "a.py,c.py")
    # Touched {a.py, c.py}: task one expects a.py (F1 2/3, finished), task two b.py (F1 0).
    report, status = drive()
    rows = {r["task"]: r for r in report["tasks"]}
    assert rows["one"]["score"] == pytest.approx(0.667, abs=0.001) and rows["one"]["finished"]
    assert rows["two"]["score"] == 0 and not rows["two"]["finished"]
    assert (report["totals"]["finished"], status) == (1, 0)


def test_bm_15_the_f1_threshold_is_one_half():
    assert benchmark_run.f1_score({"a", "b", "c"}, {"a"}) == pytest.approx(0.5)
    assert benchmark_run.f1_score({"a", "b", "c", "d"}, {"a"}) < 0.5
    assert benchmark_run.f1_score(set(), {"a"}) == 0


# --------------------------------------------------------------- cost and time


def test_bm_16_a_run_reports_finished_cost_per_finished_task_time_and_tool_calls(fake, capsys):
    report, status = drive()
    totals = report["totals"]
    assert status == 0 and report["stopped"] is None
    assert (totals["finished"], totals["tasks"]) == (5, 5)
    # 1,000 input at $2 and 200 output at $10 per million tokens: $0.004 a task.
    assert Decimal(totals["cost_usd"]) == Decimal("0.02")
    assert Decimal(totals["cost_per_finished_usd"]) == Decimal("0.004")
    assert (totals["tool_calls"], totals["failed_tool_calls"]) == (5, 0)
    assert totals["seconds"] > 0
    assert report["model"] == "claude-sonnet-5-5"
    assert report["provider_model"] == "provider/claude-sonnet-5-5"
    assert report["suite"]["id"] == "ready-made" and len(report["suite"]["hash"]) == 64
    text = benchmark_report.markdown(report)
    assert "Finished: 5 of 5 tasks." in text
    assert "$0.0040 per finished task" in text
    assert "| fix-chunk-bug | yes | 9/9 |" in text


def test_bm_17_nothing_finished_says_so_instead_of_dividing_by_zero(fake):
    report, _ = drive(mode="nothing")
    assert report["totals"]["finished"] == 0
    assert report["totals"]["cost_per_finished_usd"] is None
    assert "none finished" in benchmark_report.markdown(report)


def test_bm_18_the_expected_cost_and_the_limit_are_printed_before_the_first_task(fake, capsys):
    drive(tasks=["fix-chunk-bug"])
    err = capsys.readouterr().err
    # 80,000 input at $2 and 8,000 output at $10 per million: $0.24 a task.
    assert err.index("Expected cost: about $0.2400") < err.index("== fix-chunk-bug")
    assert "Limit: $2.00" in err


def test_bm_19_the_run_stops_when_its_real_cost_reaches_the_limit(fake, capsys):
    report, status = drive(max_usd=Decimal("0.005"))
    assert status == 2 and len(report["tasks"]) == 2
    assert "limit of $0.0050 was reached" in report["stopped"]
    assert "Stopped" in benchmark_report.markdown(report)


@pytest.mark.parametrize("limit", ["-1", "21", "0"])
def test_bm_20_the_limit_is_above_zero_and_at_most_twenty_dollars(fake, limit):
    with pytest.raises(benchmark_run.Refused):
        drive(max_usd=Decimal(limit))


def test_bm_21_a_model_with_no_price_is_refused_unless_unpriced_is_given(fake):
    with pytest.raises(benchmark_run.Refused, match="--unpriced"):
        drive(model="local-unpriced")
    assert not (fake / "state.json").exists()


def test_bm_22_an_unpriced_run_has_no_cost_and_a_token_limit_of_twice_the_expected_tokens(
        fake, monkeypatch, capsys, tmp_path):
    small = tmp_path / "small"
    shutil.copytree(READY, small)
    data = json.loads((small / "suite.json").read_text())
    data["expected_tokens"] = {"input": 300, "output": 100}
    (small / "suite.json").write_text(json.dumps(data))
    monkeypatch.setattr(benchmark_suite, "READY_MADE_FOLDER", small)
    report, status = drive(model="local-unpriced", unpriced=True)
    err = capsys.readouterr().err
    # Twice 400 tokens for 5 tasks is 4,000; each task uses 1,200, so the fourth ends it.
    assert "Token limit: 4,000 tokens" in err
    assert err.index("Token limit") < err.index("== fix-chunk-bug")
    assert status == 2 and len(report["tasks"]) == 4
    assert report["token_limit"] == 4000 and report["limit_usd"] is None
    assert report["totals"]["cost_usd"] is None
    assert "token limit of 4,000 tokens was reached" in report["stopped"]
    assert all(r["cost_usd"] is None and r["cost_note"] == "no list price"
               for r in report["tasks"])


def test_bm_23_unpriced_on_a_model_that_has_a_price_is_refused(fake):
    with pytest.raises(benchmark_run.Refused, match="--max-usd"):
        drive(unpriced=True, tasks=["fix-chunk-bug"])
    assert not (fake / "state.json").exists()


def test_bm_24_unreadable_usage_stops_a_priced_run_with_the_cost_could_not_be_read(fake):
    report, status = drive(mode="no-usage", tasks=["fix-chunk-bug", "roman-numerals"])
    row = report["tasks"][0]
    assert row["input_tokens"] is None and row["cost_note"] == "tokens unavailable"
    assert row["finished"]
    assert status == 2 and len(report["tasks"]) == 1
    assert "the cost could not be read" in report["stopped"]


def test_bm_24b_an_unreadable_token_count_stops_an_unpriced_run(fake):
    report, status = drive(model="local-unpriced", unpriced=True, mode="no-usage",
                           tasks=["fix-chunk-bug", "roman-numerals"])
    assert status == 2 and len(report["tasks"]) == 1
    assert "tokens could not be read" in report["stopped"]


def test_bm_24c_tokens_used_with_no_readable_cost_stop_a_priced_run(fake, monkeypatch):
    real = benchmark_run.usage_delta

    def unpriced(before, after):
        delta = real(before, after)
        for row in (delta or {}).values():
            row["cost"], row["status"] = None, "no_list_price"
        return delta

    monkeypatch.setattr(benchmark_run, "usage_delta", unpriced)
    report, status = drive(tasks=["fix-chunk-bug", "roman-numerals"])
    assert status == 2 and len(report["tasks"]) == 1
    assert "the cost could not be read" in report["stopped"]


def test_bm_24d_a_price_that_cannot_be_read_is_a_refusal_with_status_two(fake, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_MODE", "no-usage-price")
    with mock.patch.object(benchmark_run.Cli, "run", return_value=(1, "boom", False)):
        with pytest.raises(benchmark_run.Refused) as error:
            drive(tasks=["fix-chunk-bug"])
    assert error.value.status == 2


@pytest.mark.parametrize("field,value", [("files", ["-x.py"]), ("files", ["-"])])
def test_bm_24e_file_names_starting_with_a_dash_are_refused(tmp_path, field, value):
    folder = write_suite(tmp_path / "s", [change_task(**{field: value})])
    with pytest.raises(benchmark_suite.SuiteError):
        benchmark_suite.load(folder)


def test_bm_25_a_run_that_recorded_no_tokens_has_no_cost_not_zero(fake):
    report, _ = drive(mode="silent", tasks=["fix-chunk-bug"])
    row = report["tasks"][0]
    assert (row["input_tokens"], row["cost_usd"]) == (0, None)
    assert row["cost_note"] == "no tokens recorded"


# ---------------------------------------------------------------- early stops


def test_bm_26_five_tool_calls_that_all_fail_stop_the_run_after_that_task(fake):
    report, status = drive(mode="tools-fail")
    assert status == 2 and len(report["tasks"]) == 1
    assert report["stopped"] == "Stopped early: the model's tool calls fail."
    assert (report["totals"]["tool_calls"], report["totals"]["failed_tool_calls"]) == (5, 5)


def test_bm_27_two_first_tasks_with_no_successful_tool_call_stop_the_run(fake):
    report, status = drive(mode="no-tools")
    assert status == 2 and len(report["tasks"]) == 2
    assert "tool calls fail" in report["stopped"]


def test_bm_28b_a_turn_past_its_time_is_killed_and_recorded_and_the_run_goes_on(fake):
    with mock.patch.object(benchmark_run, "GRACE", 0):
        report, _ = drive(mode="hang", timeout=1, tasks=["fix-chunk-bug", "roman-numerals"])
    assert [r["exit_status"] for r in report["tasks"]] == ["timeout", "timeout"][:len(report["tasks"])]
    assert not report["tasks"][0]["finished"]


def test_bm_28_a_run_that_made_tool_calls_that_mostly_work_goes_on(fake):
    report, status = drive()
    assert status == 0 and len(report["tasks"]) == 5


@pytest.mark.parametrize("lines, expected", [
    ([], (0, 0)),
    (["not json", "[1]", '{"type":"text","part":{"text":"hi"}}'], (0, 0)),
    ([{"type": "tool_use", "part": {"type": "tool", "callID": "a", "state": {"status": "completed"}}}], (1, 0)),
    ([{"type": "tool_use", "part": {"type": "tool", "callID": "a", "state": {"status": "error"}}}], (1, 1)),
    ([{"type": "tool_use", "part": {"type": "tool", "callID": "a", "state": {"status": "running"}},},
      {"type": "tool_use", "part": {"type": "tool", "callID": "a", "state": {"status": "error"}}}], (1, 1)),
    ([{"type": "tool_use", "part": {"type": "tool", "callID": c, "state": {"status": s}}}
      for c, s in (("a", "completed"), ("b", "error"), ("c", "completed"))], (3, 1)),
])
def test_bm_29_tool_calls_and_errors_come_from_the_runtime_events(lines, expected):
    text = "\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines)
    assert benchmark_report.tool_counts(text) == expected


# -------------------------------------------------------------- the command


def main_with(arguments, capsys):
    with mock.patch.object(sys, "argv", ["keeplane", *arguments]):
        status = keeplane.main()
    return status, capsys.readouterr()


def test_bm_30_list_names_the_ready_made_suite(capsys):
    status, out = main_with(["benchmark", "list"], capsys)
    assert status == 0 and out.out.startswith("ready-made\t") and "5 tasks" in out.out


def test_bm_31_run_prints_the_report_and_writes_the_json(fake, capsys):
    file = fake / "report.json"
    status, out = main_with(["benchmark", "run", "--model", "claude-sonnet-5-5", "--tasks",
                             "fix-chunk-bug", "--json", str(file), "--turn-command",
                             "%s %s" % (sys.executable, FAKE), "--keep-privileges"], capsys)
    assert status == 0
    assert "# Benchmark: ready-made on claude-sonnet-5-5" in out.out
    document = json.loads(file.read_text())
    assert document["totals"]["finished"] == 1 and document["keeplane_version"]


def test_bm_32_a_stopped_run_exits_with_status_two(fake, capsys):
    status, out = main_with(["benchmark", "run", "--model", "m", "--turn-command",
                             "%s %s" % (sys.executable, FAKE), "--keep-privileges"], capsys)
    assert status == 0
    os.environ["FAKE_KEEPLANE_MODE"] = "tools-fail"
    try:
        status, out = main_with(["benchmark", "run", "--model", "m", "--turn-command",
                                 "%s %s" % (sys.executable, FAKE), "--keep-privileges"], capsys)
    finally:
        del os.environ["FAKE_KEEPLANE_MODE"]
    assert status == 2 and "tool calls fail" in out.out


def test_bm_34_an_unknown_suite_or_task_or_an_unpriced_model_exits_with_two(fake, capsys):
    base = ["benchmark", "run", "--turn-command", "%s %s" % (sys.executable, FAKE),
            "--keep-privileges"]
    for extra in (["--model", "m", "--suite", "nope"], ["--model", "m", "--tasks", "nope"],
                  ["--model", "x-unpriced"]):
        status, out = main_with(base + extra, capsys)
        assert status == 2, extra


def test_bm_35_a_signed_out_price_read_stops_with_the_cli_s_own_message(fake, capsys, monkeypatch):
    status, out = main_with(["benchmark", "price", "--model", "m", "--profile",
                             str(fake / "none")], capsys)
    assert status == 1 and "signed out" in out.err.lower()


# ---------------------------------------------------------------- extensions


def add_ext(tmp_path, monkeypatch, entries):
    """Register ``entries`` ``[(group, name, function)]`` of the sample module."""
    site = tmp_path / "site"
    for number, (group, name, function) in enumerate(entries):
        info = site / ("dist%d-0.0.0.dist-info" % number)
        info.mkdir(parents=True)
        (info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: dist%d\nVersion: 0.0.0\n" % number)
        (info / "entry_points.txt").write_text(
            "[%s]\n%s = sample_benchmark_ext_points:%s\n" % (group, name, function))
    # Only the module is copied, so the sample's own registration stays out.
    shutil.copy(EXT / "sample_benchmark_ext_points.py", site)
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setenv("PYTHONPATH", str(site))
    importlib.invalidate_caches()


def use_sample(monkeypatch):
    """The sample extension as shipped: its own `.dist-info` registers both points."""
    monkeypatch.syspath_prepend(str(EXT))
    monkeypatch.setenv("PYTHONPATH", str(EXT))
    importlib.invalidate_caches()


def test_bm_36_an_installed_suite_source_adds_a_suite_that_is_checked(fake, monkeypatch):
    mine = write_suite(fake / "mine", [change_task()])
    bad = write_suite(fake / "bad", [change_task()], {"format": 9, "id": "bad", "title": "b",
                                                      "version": "1"})
    use_sample(monkeypatch)
    monkeypatch.setenv("SAMPLE_BENCHMARK_SUITES", os.pathsep.join([str(mine), str(bad)]))
    suites, warnings = benchmark_suite.available()
    assert list(suites) == ["ready-made", "ready-made-java", "mine"]
    assert len(warnings) == 1 and "format 9" in warnings[0]


def test_bm_37_a_suite_source_cannot_replace_the_ready_made_suite(fake, monkeypatch):
    clash = write_suite(fake / "c", [change_task()], {"format": 1, "id": "ready-made",
                                                     "title": "x", "version": "9"})
    add_ext(fake, monkeypatch, [(benchmark_extensions.SUITES, "s", "suites")])
    monkeypatch.setenv("SAMPLE_BENCHMARK_SUITES", str(clash))
    suites, warnings = benchmark_suite.available()
    assert suites["ready-made"].version == "1" and "already used" in warnings[0]


def test_bm_38_a_failing_or_slow_or_wrong_suite_source_is_a_one_line_warning(
        fake, monkeypatch):
    add_ext(fake, monkeypatch, [(benchmark_extensions.SUITES, "a", "raises"),
                                (benchmark_extensions.SUITES, "b", "sleeps"),
                                (benchmark_extensions.SUITES, "c", "not_a_list")])
    monkeypatch.setattr(benchmark_extensions, "TIMEOUT", 1)
    suites, warnings = benchmark_suite.available()
    assert list(suites) == ["ready-made", "ready-made-java"] and len(warnings) == 3
    assert all("\n" not in w and "secret detail" not in w for w in warnings)
    assert any("did not finish within 1 seconds" in w for w in warnings)


def test_bm_39_at_most_three_suite_sources_are_used(fake, monkeypatch):
    add_ext(fake, monkeypatch, [(benchmark_extensions.SUITES, "s", "suites")] * 5)
    _, warnings = benchmark_extensions.suite_folders()
    assert len([w for w in warnings if "at most 3" in w]) == 2


def test_bm_40_a_results_handler_gets_the_report_and_a_failing_one_only_warns(fake, monkeypatch, capsys):
    kept = fake / "kept.json"
    add_ext(fake, monkeypatch, [(benchmark_extensions.RESULTS, "k", "keep"),
                                (benchmark_extensions.RESULTS, "r", "raises")])
    monkeypatch.setenv("SAMPLE_BENCHMARK_RESULTS", str(kept))
    report, _ = drive(tasks=["fix-chunk-bug"])
    options = benchmark_run.Options(model="m")
    capsys.readouterr()
    benchmark_run.finish_up(report, options)
    err = capsys.readouterr().err
    assert json.loads(kept.read_text())["totals"]["finished"] == 1
    assert err.count("\n") == 1 and "was not handed to" in err and "secret detail" not in err


def test_bm_41_a_slow_results_handler_is_stopped_at_the_limit(fake, monkeypatch, capsys):
    add_ext(fake, monkeypatch, [(benchmark_extensions.RESULTS, "s", "sleeps")])
    monkeypatch.setattr(benchmark_extensions, "TIMEOUT", 1)
    report, _ = drive(tasks=["fix-chunk-bug"])
    benchmark_run.finish_up(report, benchmark_run.Options(model="m"))
    assert "did not finish within 1 seconds" in capsys.readouterr().err


def test_bm_42_with_no_extension_installed_nothing_is_added(fake):
    assert benchmark_extensions.suite_folders() == ([], [])
    assert benchmark_extensions.send_results({}) == []


# ------------------------------------------------------------------- sandbox


def test_bm_43_a_secret_like_name_never_reaches_the_turn():
    env = {"PATH": "/bin", "HOME": "/h", "ANTHROPIC_API_KEY": "x" * 20,
           "LIVE_OPENAI_API_KEY": "z" * 20, "GITHUB_TOKEN": "t" * 20}
    assert benchmark_run.clean_environment(env) == {"PATH": "/bin", "HOME": "/h"}
    assert benchmark_run.scrub("a sk-secret-value-123 b", {"OPENAI_API_KEY": "sk-secret-value-123"}) == "a [redacted] b"


def test_bm_44_users_are_only_dropped_when_the_container_is_declared():
    for sandbox, keep, root, expected in ((True, False, True, True), (False, False, True, False),
                                          (True, True, True, False), (True, False, False, False)):
        with mock.patch("os.geteuid", return_value=0 if root else 1000):
            assert benchmark_run.should_drop(sandbox, keep) is expected


def test_bm_45_as_root_without_a_declared_container_the_run_is_refused(fake):
    with mock.patch("os.geteuid", return_value=0):
        with pytest.raises(benchmark_run.Refused, match="--sandbox-users"):
            benchmark_run.run(benchmark_run.Options(model="m", turn_command=[str(FAKE)]))
    with mock.patch("os.geteuid", return_value=1000):
        with pytest.raises(benchmark_run.Refused):
            benchmark_run.run(benchmark_run.Options(model="m", sandbox_users=True,
                                                    turn_command=[str(FAKE)]))


def test_bm_46_as_root_the_turn_runs_as_nobody_without_groups():
    seen = []
    real = benchmark_run.subprocess.Popen

    def spy(*args, **kwargs):
        seen.append(kwargs)
        kwargs = {k: v for k, v in kwargs.items() if k not in ("user", "group", "extra_groups")}
        return real(*args, **kwargs)

    with mock.patch.object(benchmark_run.subprocess, "Popen", spy):
        benchmark_run.run_process([sys.executable, "-c", "pass"], ROOT, {}, 30, drop=True)
    assert [seen[0][k] for k in ("user", "group", "extra_groups")] == [65534, 65534, []]


@pytest.mark.skipif(os.geteuid() != 0, reason="needs root to drop privileges")
def test_bm_47_a_process_the_turn_left_behind_is_killed_before_scoring(monkeypatch):
    open_folder = Path(tempfile.mkdtemp())
    os.chmod(open_folder, 0o777)
    (open_folder / "state.json").write_text("{}")
    os.chmod(open_folder / "state.json", 0o666)
    monkeypatch.setenv("FAKE_KEEPLANE_STATE", str(open_folder / "state.json"))
    monkeypatch.setenv("FAKE_KEEPLANE_MODE", "leave")
    options = benchmark_run.Options(
        model="claude-sonnet-5-5", turn_command=[sys.executable, str(FAKE)],
        sandbox_users=True, timeout=60, tasks=["fix-chunk-bug"])
    report, _ = benchmark_run.run(options)
    assert report["tasks"][0]["finished"]
    assert benchmark_run.processes_of(benchmark_run.UNPRIVILEGED) == []
    shutil.rmtree(open_folder, ignore_errors=True)


# ----------------------------------------------------------- the CLI's price read


def test_bm_48_the_cli_reads_a_price_and_treats_an_older_server_as_no_price():
    from components.cli import server_connection

    answer = json.dumps({"model_id": "m", "price": {"input_per_million": "2.50",
                                                    "output_per_million": "10"},
                         "provider_model": "p/m"})
    with mock.patch.object(server_connection, "request", return_value=answer):
        got = server_connection.model_price("https://k.example", "m", "token")
    assert got["price"] == {"input_per_million": "2.50", "output_per_million": "10"}
    assert got["provider_model"] == "p/m"
    older = server_connection.ConnectionError("not found", 404)
    with mock.patch.object(server_connection, "request", side_effect=older):
        assert server_connection.model_price("https://k.example", "m", "t")["price"] is None


@pytest.mark.parametrize("body", ["[]", "{}", '{"model_id":"other","price":null}',
                                  '{"model_id":"m","price":{"input_per_million":"x",'
                                  '"output_per_million":"1"}}'])
def test_bm_49_a_price_answer_the_cli_cannot_use_is_refused(body):
    from components.cli import server_connection

    with mock.patch.object(server_connection, "request", return_value=body):
        with pytest.raises(server_connection.ConnectionError):
            server_connection.model_price("https://k.example", "m", "token")


# ------------------------------------------- the profile children use, and failures


def captured_options(capsys, arguments):
    """The options `benchmark run` builds for ``arguments`` (the run itself is stopped)."""
    seen = []

    def stop(options):
        seen.append(options)
        raise benchmark_run.Refused("stopped")

    with mock.patch.object(benchmark_run, "run", side_effect=stop):
        main_with(["benchmark", "run", "--model", "m", *arguments], capsys)
    return seen[0]


def test_bm_58_children_get_a_profile_only_when_one_was_given(capsys):
    assert captured_options(capsys, []).profile is None
    assert captured_options(capsys, ["--profile", "/some/profile"]).profile == "/some/profile"
    # With no profile given the child reads its own home's default, never the
    # default of the user that runs `benchmark run` (a root-only folder).
    cli = benchmark_run.Cli(["keeplane"], "/home/dev", False, None)
    assert "--profile" not in cli.profile


@pytest.mark.parametrize("error, kind", [
    (PermissionError("/root/secret-path"), "permission denied"),
    (FileNotFoundError("/root/secret-path"), "file not found"),
    (OSError("/root/secret-path"), "file or network error"),
    (ValueError("/root/secret-path"), "unexpected value"),
    (TypeError("/root/secret-path"), "unexpected value type"),
])
def test_bm_59_the_generic_failure_names_a_reason_and_nothing_from_the_error(
        capsys, error, kind):
    with mock.patch.object(benchmark_run, "run", side_effect=error):
        status, out = main_with(["benchmark", "run", "--model", "m"], capsys)
    assert status == 1
    assert out.err.strip() == (
        "Cannot complete this Keeplane command securely (reason: %s)." % kind)


# ------------------------------------------------ a task the provider refused (BM-60 to BM-69)
def answers(value):
    os.environ["FAKE_KEEPLANE_ANSWERS"] = value


@pytest.fixture
def answered():
    yield answers
    os.environ.pop("FAKE_KEEPLANE_ANSWERS", None)


# BM-60
@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_bm_60_a_refusal_as_the_last_answer_makes_an_unfinished_task_not_run_and_stops_the_unit(
    fake, answered, status
):
    answers("0,3,0,%d" % status)
    report, code = drive(mode="nothing")
    first = report["tasks"][0]
    # The result shape stays: finished is a boolean, the time and exit status are numbers.
    assert first["finished"] is False and isinstance(first["seconds"], float)
    assert first["exit_status"] == 0
    assert first["not_run"] == "provider refused the request (HTTP %d)" % status
    # What it did use is still counted.
    assert first["input_tokens"] and first["cost_usd"] is not None
    # Only started tasks are listed; the rest are named apart, with the reason.
    assert len(report["tasks"]) == 1
    assert len(report["not_started"]) == report["planned_tasks"] - 1
    assert code == 2 and "provider refused the request (HTTP %d)" % status in report["stopped"]
    assert report["provider_refused"] == status and report["stop_kind"] == "provider"
    totals = report["totals"]
    assert (totals["tasks"], totals["finished"], totals["ran"]) == (1, 0, 0)
    assert totals["not_run"] == report["planned_tasks"]
    assert totals["cost_usd"] is not None


# BM-61
def test_bm_61_a_refusal_followed_by_a_success_is_judged_as_before(fake, answered):
    answers("1,1,0,200")
    report, _ = drive(tasks=["fix-chunk-bug"])
    assert report["tasks"][0]["not_run"] is None and report["tasks"][0]["finished"] is True
    assert "provider_refused" not in report


# BM-62
def test_bm_62_a_server_error_or_no_answer_is_not_a_refusal(fake, answered):
    for line in ("0,0,2,500", "0,0,0,none", "0,2,0,404", "0,1,0,400"):
        answers(line)
        report, _ = drive(mode="nothing", tasks=["fix-chunk-bug"])
        assert report["tasks"][0]["not_run"] is None and report["tasks"][0]["finished"] is False


# BM-63
def test_bm_63_the_report_says_how_many_ran_and_never_the_providers_words(fake, answered):
    answers("0,2,0,402")
    report, _ = drive(mode="nothing")
    text = benchmark_report.markdown(report)
    assert "Finished: 0 of 0 tasks that ran; 5 not run: provider refused the request (HTTP 402)." in text
    assert "| not run |" in text and "Stopped:" in text


# BM-64
def test_bm_64_score_first_a_finished_task_is_finished_whatever_a_late_answer_said(fake, answered):
    answers("5,1,0,429")
    report, _ = drive(tasks=["fix-chunk-bug"])
    assert report["tasks"][0]["finished"] is True and report["tasks"][0]["not_run"] is None
    assert "stop_kind" not in report


# BM-77
def test_bm_77_a_task_log_keeps_a_refusal_s_status_and_none_of_its_words(
        fake, answered, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_REFUSAL_EVENT", "402")
    answers("0,2,0,402")
    logs = tmp_path / "logs"
    drive(mode="nothing", tasks=["fix-chunk-bug"], log_dir=str(logs))
    text = next(logs.iterdir()).read_text()
    assert '"status":402' in text
    for word in ("made-up refusal", "acct-0000", "user_made_up_0000", "response"):
        assert word not in text


# BM-66
def test_bm_66_the_file_is_read_as_numbers_only_and_a_bad_one_is_unknown(tmp_path):
    from components.cli import benchmark_answers as ba

    target = tmp_path / "a.json"
    good = {"ok": 0, "client": 3, "server": 0, "last": 402, "last_model": "m", "cause": None}
    target.write_text(json.dumps(good))
    target.chmod(0o600)
    assert ba.read(str(target), ("m",))["last"] == 402
    # A model name the unit does not know is dropped; the numbers stay.
    assert ba.read(str(target), ("other",))["last_model"] is None
    for bad in ({**good, "last": 99}, {**good, "ok": -1}, {**good, "ok": True},
                {**good, "cause": "x"}, {**good, "client": "3"}, [1], "text"):
        target.write_text(json.dumps(bad))
        target.chmod(0o600)
        assert ba.read(str(target), ("m",)) is None
    target.write_text("not json")
    target.chmod(0o600)
    assert ba.read(str(target)) is None
    assert ba.read(str(tmp_path / "missing.json")) is None
    target.write_text(" " * 5000)
    target.chmod(0o600)
    assert ba.read(str(target)) is None
    link = tmp_path / "link.json"
    target.write_text(json.dumps(good))
    target.chmod(0o600)
    link.symlink_to(target)
    assert ba.read(str(link), ("m",)) is None  # a link is never followed


# BM-67
def test_bm_67_keeplane_s_own_refusals_are_named_apart_from_the_provider_s(fake, answered):
    answers("0,1,0,401,sign_in")
    report, code = drive(mode="nothing")
    assert report["tasks"][0]["not_run"] == "the Keeplane sign-in expired"
    assert report["stop_kind"] == "sign_in" and "provider_refused" not in report
    answers("0,1,0,403,not_allowed")
    report, _ = drive(mode="nothing")
    assert report["tasks"][0]["not_run"] == "the project does not allow this model"
    assert report["stop_kind"] == "not_allowed" and "provider_refused" not in report


# BM-114
def test_bm_114_a_model_not_set_up_for_use_is_not_run_and_stops_only_its_unit(fake, answered):
    answers("0,1,0,403,not_installed")
    report, code = drive(mode="nothing")
    reason = "the model is not set up for use right now"
    assert [t["not_run"] for t in report["tasks"]] == [reason]
    assert report["stop_kind"] == "not_installed" and "provider_refused" not in report
    assert report["stopped"] == "Stopped: %s, so the remaining tasks were not run." % reason
    assert {t["not_run"] for t in report["not_started"]} == {reason}
    assert report["totals"]["ran"] == 0 and code == 2


# BM-68
def test_bm_68_a_refusal_with_no_tokens_cost_nothing(fake, answered, monkeypatch):
    answers("0,1,0,402")
    monkeypatch.setenv("FAKE_KEEPLANE_UNCOUNTED", "1")
    report, _ = drive(mode="nothing", tasks=["fix-chunk-bug"])
    task = report["tasks"][0]
    assert task["not_run"] and task["cost_usd"] == "0" and task["cost_note"] is None
    assert report["totals"]["cost_usd"] == "0"


# BM-69
def test_bm_69_an_unreadable_or_missing_file_is_unknown_not_refused(fake):
    report, _ = drive(mode="nothing", tasks=["fix-chunk-bug"])
    assert report["tasks"][0]["not_run"] is None


# ------------------------------------------- a task that never reached the model (BM-94 to BM-99)
REFUSAL = "machine-wide OpenCode settings are on this computer"


@pytest.fixture
def unreached(fake, monkeypatch):
    monkeypatch.delenv("FAKE_KEEPLANE_NO_REQUEST_CAUSE", raising=False)
    monkeypatch.delenv("FAKE_KEEPLANE_NO_REQUEST_REASON", raising=False)
    return lambda tasks: monkeypatch.setenv("FAKE_KEEPLANE_NO_REQUEST", tasks)


# BM-94
def test_bm_94_a_one_task_run_that_did_not_run_exits_non_zero_with_its_own_line(unreached, capsys):
    unreached("all")
    report, code = drive(tasks=["fix-chunk-bug"])
    task = report["tasks"][0]
    assert code == 2 and report["stopped"] is None
    assert (task["finished"], task["not_run"], task["refusal"]) == (False, REFUSAL, "no_request")
    assert task["cost_usd"] == "0" and task["cost_note"] is None
    totals = report["totals"]
    assert (totals["tasks"], totals["ran"], totals["not_run"], totals["finished"]) == (1, 0, 1, 0)
    assert totals["cost_usd"] == "0" and totals["cost_per_finished_usd"] is None
    assert totals["failed_share"] is None and report["planned_tasks"] == 1
    assert "not_started" not in report and "stop_kind" not in report
    line = "Nothing ran: the task did not reach the model."
    assert line in capsys.readouterr().err
    text = benchmark_report.markdown(report)
    assert line in text and "| not run |" in text
    assert "Finished: 0 of 0 tasks that ran; 1 not run: %s." % REFUSAL in text


# BM-95
def test_bm_95_a_mixed_run_goes_on_and_counts_only_the_tasks_that_ran(unreached, monkeypatch):
    names = ["fix-chunk-bug", "roman-numerals", "leaderboard-top"]
    alone, _ = drive(tasks=[names[0], names[2]])
    Path(os.environ["FAKE_KEEPLANE_STATE"]).unlink()
    unreached("roman-numerals")
    report, code = drive(tasks=names)
    assert code == 0 and report["stopped"] is None
    assert {t["task"]: (t["finished"], bool(t["not_run"])) for t in report["tasks"]} == {
        names[0]: (True, False), names[1]: (False, True), names[2]: (True, False)}
    totals = report["totals"]
    assert (totals["tasks"], totals["ran"], totals["not_run"], totals["finished"]) == (3, 2, 1, 2)
    assert report["planned_tasks"] == 3
    for name in ("finished", "cost_usd", "cost_per_finished_usd", "cost", "failed_share",
                 "provider_charge_usd", "tool_calls", "failed_tool_calls"):
        assert totals[name] == alone["totals"][name], name
    text = benchmark_report.markdown(report)
    assert "Finished: 2 of 2 tasks that ran; 1 not run:" in text and "Nothing ran" not in text


# BM-96
def test_bm_96_two_first_tasks_that_did_not_run_still_stop_the_run(unreached):
    unreached("all")
    report, code = drive()
    assert code == 2 and len(report["tasks"]) == 2
    assert report["stopped"] == (
        "Stopped early: the first two tasks did not reach the model (%s)." % REFUSAL)
    assert "stop_kind" not in report and "not_started" not in report
    assert (report["totals"]["ran"], report["totals"]["not_run"]) == (0, 2)
    assert "Nothing ran" not in benchmark_report.markdown(report)


# BM-97
def test_bm_97_after_a_crash_nothing_the_command_printed_is_kept_as_the_reason(
        unreached, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_NO_REQUEST_CAUSE", "no_request_crash")
    unreached("all")
    report, code = drive(tasks=["fix-chunk-bug"])
    assert code == 2
    assert report["tasks"][0]["not_run"] == (
        "keeplane code failed before any request to the model")
    for text in (json.dumps(report), benchmark_report.markdown(report)):
        assert "made-up-exception-text" not in text


# BM-98
def test_bm_98_without_the_command_s_word_the_task_stays_not_finished(unreached, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_NO_REQUEST_CAUSE", "unwritten")
    unreached("all")
    report, code = drive(tasks=["fix-chunk-bug"])
    task = report["tasks"][0]
    assert code == 0 and task["not_run"] is None and task["finished"] is False
    assert report["totals"]["ran"] == 1 and report["totals"]["not_run"] == 0


# BM-99
def test_bm_99_several_reasons_are_each_named_with_their_count():
    row = {"not_run": "first reason"}
    report = {"tasks": [row, row, {"not_run": "second reason"}, {"not_run": None}]}
    assert benchmark_report.not_run_reasons(report) == "first reason (2); second reason (1)"


# BM-104
def test_bm_104_a_task_that_sent_no_request_has_no_charge_to_wait_for():
    charged = {"provider_charge_usd": "0.25"}
    unsent = {"provider_charge_usd": None, "refusal": "no_request"}
    assert benchmark_report.charge_totals([charged, unsent, charged])[0] == Decimal("0.50")
    assert benchmark_report.charge_totals([unsent])[0] is None
    assert benchmark_report.charge_totals([charged, {"provider_charge_usd": None}])[0] is None


# BM-105
@pytest.mark.parametrize("code", [
    "sk-made-up-0000000000", "/home/someone/opencode.json", "", None, 7, ["other"],
    "unknown key 'made-up'"])
def test_bm_105_an_unknown_code_reads_as_other_and_is_never_echoed(unreached, tmp_path, code):
    from components.cli import benchmark_answers as ba

    target = tmp_path / "a.json"
    target.write_text(json.dumps({"ok": 0, "client": 0, "server": 0, "last": None,
                                  "cause": "no_request", "reason": code}))
    target.chmod(0o600)
    found = ba.read(str(target))
    assert found["reason"] == "other"
    assert benchmark_run.no_request_reason(found) == ba.NO_REQUEST_REASONS["other"]


def test_bm_105_a_whole_report_holds_no_word_of_an_unknown_code(unreached, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_NO_REQUEST_REASON", "sk-made-up-0000000000")
    unreached("all")
    report, _ = drive()
    for text in (json.dumps(report), benchmark_report.markdown(report)):
        assert "sk-made-up" not in text and "made-up refusal" not in text
    assert report["tasks"][0]["not_run"] == "keeplane code stopped before any request to the model"


# BM-106
def test_bm_106_a_null_cause_stays_not_finished(unreached, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_NO_REQUEST_CAUSE", "none")
    unreached("all")
    report, code = drive(tasks=["fix-chunk-bug"])
    task = report["tasks"][0]
    assert task["exit_status"] == 1 and task["not_run"] is None
    assert code == 0 and report["totals"]["ran"] == 1


def unsent():
    record = {"finished": False, "exit_status": 1, "tool_calls": 0, "sent_requests": 0,
              "input_tokens": 0, "cache_write_tokens": 0, "cache_read_tokens": 0,
              "output_tokens": 0}
    answers = {"ok": 0, "client": 0, "server": 0, "last": None, "cause": "no_request"}
    return record, answers


# BM-107: each guard of "no request made", alone.
@pytest.mark.parametrize("where, name, value", [
    (0, "tool_calls", 1), (0, "sent_requests", 1), (0, "exit_status", 0), (0, "finished", True),
    (0, "input_tokens", 1), (0, "cache_write_tokens", 1), (0, "cache_read_tokens", 1),
    (0, "output_tokens", 1), (1, "ok", 1), (1, "client", 1), (1, "server", 1), (1, "last", 200),
    (1, "cause", None), (1, "cause", "sign_in")])
def test_bm_107_one_sign_against_it_and_the_task_is_not_called_unsent(where, name, value):
    assert benchmark_run.no_request_made(*unsent()) is True
    found = unsent()
    found[where][name] = value
    assert benchmark_run.no_request_made(*found) is False


# BM-108
@pytest.mark.parametrize("unrun", ["fix-chunk-bug", "leaderboard-top"])
def test_bm_108_one_task_that_ran_is_not_enough_to_say_the_tool_calls_fail(unreached, unrun):
    unreached(unrun)
    report, code = drive(mode="no-tools", tasks=["fix-chunk-bug", "leaderboard-top"])
    assert code == 0 and report["stopped"] is None and len(report["tasks"]) == 2
    # With a third task, the two that ran decide it.
    report, code = drive(mode="no-tools",
                         tasks=["fix-chunk-bug", "leaderboard-top", "roman-numerals"])
    assert code == 2 and len(report["tasks"]) == 3
    assert report["stopped"] == "Stopped early: %s." % benchmark_run.TOOLS_FAIL


# BM-78 to 92: the spending limits hold inside a task (each turn gets a cost cap).
def turns(path):
    """The arguments of each `code` turn the stand-in saw, as dicts of the cap options."""
    found = []
    for line in Path(path).read_text().splitlines():
        arguments = json.loads(line)
        found.append({"cap": arguments[arguments.index("--max-usd") + 1]
                      if "--max-usd" in arguments else None,
                      "rates": arguments[arguments.index("--cost-rates") + 1]
                      if "--cost-rates" in arguments else None})
    return found


@pytest.fixture
def seen(fake, monkeypatch):
    path = fake / "turns.jsonl"
    monkeypatch.setenv("FAKE_KEEPLANE_ARGS", str(path))
    monkeypatch.delenv("FAKE_KEEPLANE_SCALE", raising=False)
    return path


# BM-78
def test_bm_78_each_task_gets_a_cap_equal_to_what_is_left_of_the_limit(seen):
    # A task costs $0.004 (1,000 input at $2, 200 output at $10 per million).
    report, status = drive(max_usd=Decimal("0.01"), tasks=["fix-chunk-bug", "roman-numerals",
                                                           "leaderboard-top", "report-refactor"])
    caps = [t["cap"] for t in turns(seen)]
    assert caps == ["0.010000", "0.006000", "0.002000"]
    assert all(t["rates"] == "2,2,2,10" for t in turns(seen))
    # The third task would cost $0.004: it is stopped at $0.002, and the limit is reached.
    last = report["tasks"][-1]
    assert len(report["tasks"]) == 3 and status == 2
    assert last["exit_status"] == 125 and last["cost_capped_usd"] == "0.002000"
    assert last["finished"] is False and last["not_run"] is None
    assert Decimal(last["cost_usd"]) == Decimal("0.002")
    assert "limit of $0.0100 was reached (the cost counted for the limit $0.0100)" in report["stopped"]
    assert [t["cost_capped_usd"] for t in report["tasks"][:2]] == [None, None]


# BM-79
def test_bm_79_a_per_task_cap_is_used_when_it_is_the_smallest(seen):
    report, status = drive(max_task_usd=Decimal("0.003"),
                           tasks=["fix-chunk-bug", "roman-numerals"])
    assert [t["cap"] for t in turns(seen)] == ["0.003000", "0.003000"]
    # Both tasks would cost $0.004: each is stopped at its cap and the run goes on.
    assert status == 0 and len(report["tasks"]) == 2
    assert [t["cost_capped_usd"] for t in report["tasks"]] == ["0.003000", "0.003000"]
    assert not any(t["finished"] for t in report["tasks"])
    assert report["totals"]["cost_capped"] == 2
    text = benchmark_report.markdown(report)
    assert "Task fix-chunk-bug was stopped at its cost cap of $0.0030." in text
    assert "| no (cost cap) |" in text


# BM-80
def test_bm_80_what_is_left_of_the_limit_is_used_when_it_is_smaller_than_the_task_cap(seen):
    drive(max_usd=Decimal("0.01"), max_task_usd=Decimal("0.006"),
          tasks=["fix-chunk-bug", "roman-numerals"])
    assert [t["cap"] for t in turns(seen)] == ["0.006000", "0.006000"]
    drive(max_usd=Decimal("0.007"), max_task_usd=Decimal("0.006"),
          tasks=["fix-chunk-bug", "roman-numerals"])
    assert [t["cap"] for t in turns(seen)][2:] == ["0.006000", "0.003000"]


# BM-81
def test_bm_81_an_unpriced_run_has_no_cap_and_the_command_line_is_unchanged(seen, monkeypatch):
    monkeypatch.setenv("FAKE_KEEPLANE_PRICE", "none")
    drive(unpriced=True, tasks=["fix-chunk-bug"])
    assert turns(seen) == [{"cap": None, "rates": None}]
    with pytest.raises(benchmark_run.Refused, match="needs a model with a price"):
        drive(unpriced=True, max_task_usd=Decimal("1"))


# BM-82
@pytest.mark.parametrize("value", ["0", "-1", "20.01"])
def test_bm_82_the_task_cap_is_above_zero_and_at_most_the_most_a_limit_can_be(fake, value):
    with pytest.raises(benchmark_run.Refused, match="--max-task-usd"):
        drive(max_task_usd=Decimal(value))


# BM-84
def test_bm_84_cost_rates_give_each_cache_kind_its_own_rate_else_the_input_rate():
    plain = {"input_per_million": Decimal("3"), "output_per_million": Decimal("15")}
    assert benchmark_run.cost_rates_argument(plain) == "3,3,3,15"
    cached = dict(plain, cache_write_per_million=Decimal("3.75"),
                  cache_read_per_million=Decimal("0.3"))
    assert benchmark_run.cost_rates_argument(cached) == "3,3.75,0.3,15"
    assert benchmark_run.read_price({"input_per_million": "3", "output_per_million": "15",
                                     "cache_read_per_million": "0.30"}) == dict(
        plain, cache_read_per_million=Decimal("0.30"))
    assert benchmark_run.read_price(None) is None


# BM-85
def test_bm_85_the_cap_is_cut_down_to_a_millionth_and_is_zero_when_nothing_is_left():
    options = benchmark_run.Options(max_task_usd=None)
    figures = {"limit_usd": Decimal("1")}
    assert benchmark_run.task_cap(figures, Decimal("0.3333339"), options) == Decimal("0.666666")
    assert benchmark_run.task_cap(figures, Decimal("1"), options) == Decimal(0)
    assert benchmark_run.task_cap({"limit_usd": None}, Decimal(0), options) is None


# BM-86
def test_bm_86_the_cli_reads_the_cache_rates_when_the_server_sends_them():
    from components.cli import server_connection

    answer = json.dumps({"model_id": "m", "price": {
        "input_per_million": "3", "output_per_million": "15",
        "cache_write_per_million": "3.75", "cache_read_per_million": "0.30"},
        "provider_model": "p/m"})
    with mock.patch.object(server_connection, "request", return_value=answer):
        got = server_connection.model_price("https://k.example", "m", "token")
    assert got["price"]["cache_read_per_million"] == "0.30"
    bad = answer.replace('"0.30"', '"x"')
    with mock.patch.object(server_connection, "request", return_value=bad):
        with pytest.raises(server_connection.ConnectionError):
            server_connection.model_price("https://k.example", "m", "token")


# BM-87 to 92: notes after the first review of the cap.
def test_bm_87_two_capped_tasks_with_no_tool_call_do_not_stop_the_run_as_tools_failing(
        seen, monkeypatch):
    # Each task would cost $0.004 and is stopped at $0.003, before any tool call.
    report, status = drive(mode="no-tools", max_task_usd=Decimal("0.003"),
                           tasks=["fix-chunk-bug", "roman-numerals", "leaderboard-top"])
    assert status == 0 and len(report["tasks"]) == 3
    assert report["stopped"] is None
    assert all(t["cost_capped_usd"] for t in report["tasks"])


# BM-88
@pytest.mark.parametrize("flag", ["max_task_usd", "max_usd"])
def test_bm_88_a_nan_limit_is_refused_with_the_normal_message(fake, capsys, flag):
    with pytest.raises(benchmark_run.Refused, match="must be more than 0"):
        drive(**{flag: Decimal("NaN")})
    option = "--" + flag.replace("_", "-")
    status, out = main_with(["benchmark", "run", "--turn-command", "%s %s" % (sys.executable, FAKE),
                             "--keep-privileges", "--model", "m", option, "NaN"], capsys)
    assert status == 2 and "Traceback" not in out.err and "must be more than 0" in out.err


# BM-89
def test_bm_89_the_provider_charge_floor_counts_in_what_is_left_for_the_cap(seen):
    real = benchmark_run.run_task

    def with_charge(*arguments, **keywords):
        record = real(*arguments, **keywords)
        record["provider_charge_floor_usd"] = "0.007"  # More than the $0.004 estimate.
        return record

    with mock.patch.object(benchmark_run, "run_task", with_charge):
        drive(max_usd=Decimal("0.01"), tasks=["fix-chunk-bug", "roman-numerals"])
    assert [t["cap"] for t in turns(seen)] == ["0.010000", "0.003000"]


# BM-90
def test_bm_90_the_capped_report_says_when_the_work_passed(fake):
    report, _ = drive(max_task_usd=Decimal("0.003"), tasks=["fix-chunk-bug"])
    task = report["tasks"][0]
    task.update(finished=True, kind="tests")
    text = benchmark_report.markdown(report)
    assert "stopped at its cost cap of $0.0030, and its work passed." in text
    task.update(kind="change")
    assert "and its work scored as finished." in benchmark_report.markdown(report)


# BM-91
def test_bm_91_less_than_a_millionth_left_starts_no_task_and_the_cap_is_never_raised():
    options = benchmark_run.Options()
    figures = {"limit_usd": Decimal("1")}
    assert benchmark_run.task_cap(figures, Decimal("0.9999995"), options) == Decimal(0)
    assert benchmark_run.task_cap(figures, Decimal("0.9999990"), options) == Decimal("0.000001")


# BM-92
def test_bm_92_a_run_with_less_than_a_millionth_left_stops_before_the_next_task(fake, seen):
    real = benchmark_run.run_task

    def spend(*arguments, **keywords):
        record = real(*arguments, **keywords)
        record["cost_usd"] = "0.0099999"
        return record

    with mock.patch.object(benchmark_run, "run_task", spend):
        report, status = drive(max_usd=Decimal("0.01"), tasks=["fix-chunk-bug", "roman-numerals"])
    assert status == 2 and len(report["tasks"]) == 1 and len(turns(seen)) == 1
    assert "limit of $0.0100 was reached" in report["stopped"]


# BM-93
def test_bm_93_an_old_report_that_names_a_pair_is_shown_as_a_past_record(fake):
    report, _ = drive(tasks=["fix-chunk-bug"])
    assert "Past record" not in benchmark_report.markdown(report)
    report["pair"] = "duo\x1b"
    lines = benchmark_report.markdown(report).splitlines()
    after = lines[lines.index("- Model: claude-sonnet-5-5") + 1]
    assert after == (
        "- Past record: a run of the pair duo, a removed feature. Not this model's own result."
    )
