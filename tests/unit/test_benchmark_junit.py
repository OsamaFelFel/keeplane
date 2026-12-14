"""The `junit` runner and the `ready-made-java` suite.

Cases: tests/unit/benchmark-junit-cases.md (BJ-01 to BJ-20). A test that compiles and runs
Java is skipped when no JDK is on PATH or no JUnit console jar (KEEPLANE_JUNIT_JAR, the
pinned 1.11.4 file) is available; CI has both. No model, key or network is used.
"""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from components.cli import benchmark_run, benchmark_suite
from tests.unit.test_benchmark import drive, fake, main_with  # noqa: F401  (the fixture)

ROOT = Path(__file__).resolve().parents[2]
JAVA = benchmark_suite.READY_MADE_JAVA_FOLDER
SOLUTIONS = ROOT / "tests/real_tasks/solutions/ready-made-java"


def _jar():
    path = os.environ.get(benchmark_run.JUNIT_JAR_ENV)
    try:
        data = Path(path).read_bytes() if path else b""
    except OSError:
        return None
    return path if hashlib.sha256(data).hexdigest() == benchmark_run.JUNIT_JAR_SHA256 else None


def _jdk():
    try:
        return benchmark_run.javac_release() >= 17
    except benchmark_run.JdkMissing:
        return False


JAR = _jar()
if os.environ.get(benchmark_run.JUNIT_JAR_ENV) and not (JAR and _jdk()):
    # A misconfigured CI must not turn the check into a skip.
    raise RuntimeError("KEEPLANE_JUNIT_JAR is set but there is no usable JDK 17+ or the file "
                       "is not the pinned jar")
needs_java = pytest.mark.skipif(
    not (JAR and _jdk()), reason="needs a JDK 17+ and the pinned JUnit console jar "
    "(KEEPLANE_JUNIT_JAR)")

CALC = """package demo;

public final class Calc {
    public static int add(int a, int b) {
        return a + b;
    }
}
"""
CALC_TEST = """package demo;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Disabled;
import org.junit.jupiter.api.Test;

public class CalcTest {
    @Test
    void adds() {
        assertEquals(5, Calc.add(2, 3));
    }

    @Test
    void addsNegative() {
        assertEquals(-1, Calc.add(2, -3));
    }

    @Disabled
    @Test
    void skipped() {
        assertEquals(1, 1);
    }
}
"""


def junit_task(tmp_path, **edit):
    """A tiny junit suite (one task, library `demo`) and the loaded task."""
    folder = tmp_path / "suite"
    base = folder / "tasks" / "calc"
    (base / "repo/src/main/java/demo").mkdir(parents=True)
    (base / "repo/src/main/java/demo/Calc.java").write_text(CALC.replace("a + b", "a - b"))
    (base / "scoring/tests/demo").mkdir(parents=True)
    (base / "scoring/tests/demo/CalcTest.java").write_text(CALC_TEST)
    task = {"id": "calc", "title": "Calc", "prompt": "add is wrong", "kind": "tests",
            "runner": "junit", "java_release": 17, "packages": ["demo"],
            "scored_files": ["src/main/java"], "hidden_tests": "tests", "tests": 3,
            "time_limit_s": 60, **edit}
    (base / "task.json").write_text(json.dumps(task))
    (folder / "suite.json").write_text(json.dumps(
        {"format": 1, "id": "tiny", "title": "Tiny", "version": "1"}))
    return benchmark_suite.load(folder).tasks[0]


def work_of(task, tmp_path, fixed=False):
    work = tmp_path / "work" / "repo"
    shutil.copytree(task["dir"] / "repo", work)
    if fixed:
        (work / "src/main/java/demo/Calc.java").write_text(CALC)
    return work


def score(work, task, **more):
    return benchmark_run.score_tests(work, task, "python", 120, False, more.pop("jar", JAR))


# ------------------------------------------------------------------ the suite


def test_bj_01_the_java_suite_is_format_one_with_eight_junit_tasks():
    suite = benchmark_suite.load(JAVA)
    assert (suite.id, suite.version, len(suite.tasks)) == ("ready-made-java", "1", 8)
    assert suite.expected["input"] > 0 and suite.expected["output"] > 0
    assert "ready-made-java" in benchmark_suite.available()[0]
    for task in suite.tasks:
        assert task["kind"] == "tests" and task["runner"] == "junit"
        assert task["java_release"] == 17 and task["packages"] == ["com.google.gson"]
        assert task["scored_files"] == ["src/main/java"] and task["time_limit_s"] == 900
        repo = {p for p in (task["dir"] / "repo").rglob("*") if p.is_file()}
        assert not [p for p in repo if "Test" in p.name or p.suffix not in (".java", "")]
        tests = list((task["dir"] / "scoring" / task["hidden_tests"]).rglob("*Test.java"))
        assert tests and task["tests"] > 0


def test_bj_02_the_licence_and_notice_are_kept_and_the_commit_is_named():
    assert "Apache License" in (JAVA / "LICENSE").read_text()
    notice = (JAVA / "NOTICE").read_text()
    assert "b222bd63834fe33649c621ecf25b8b1d1f9b0640" in notice
    assert "github.com/google/gson" in notice
    for task in benchmark_suite.load(JAVA).tasks:
        assert (task["dir"] / "repo/LICENSE").is_file()


def test_bj_03_no_production_code_needs_more_than_the_jdk():
    for path in JAVA.rglob("*.java"):
        text = path.read_text()
        assert "errorprone" not in text, path
        assert "com.google.common" not in text and "com.google.truth" not in text, path
        assert "org.junit.Test" not in text and "org.junit.runner" not in text, path


def test_bj_04_no_reference_solution_ships_with_the_suite():
    assert not [p for p in JAVA.rglob("*") if "solution" in p.name]
    assert {p.name for p in SOLUTIONS.iterdir()} == {t["id"] for t in benchmark_suite.load(JAVA).tasks}


@needs_java
def test_bj_05_each_start_fails_each_solution_passes_and_each_solution_file_matters(tmp_path):
    for task in benchmark_suite.load(JAVA).tasks:
        start = tmp_path / task["id"] / "repo"
        shutil.copytree(task["dir"] / "repo", start)
        passed, total = score(start, task)
        assert total == task["tests"] and passed < total, task["id"]
        shutil.copytree(SOLUTIONS / task["id"], start, dirs_exist_ok=True)
        assert score(start, task) == (task["tests"], task["tests"]), task["id"]
        changed = sorted(p.relative_to(SOLUTIONS / task["id"])
                         for p in (SOLUTIONS / task["id"]).rglob("*.java"))
        assert len(changed) >= 2, task["id"]
        for name in changed:  # Put one file back as it was at the start: tests fail.
            shutil.copy(task["dir"] / "repo" / name, start / name)
            assert score(start, task)[0] < task["tests"], (task["id"], str(name))
            shutil.copy(SOLUTIONS / task["id"] / name, start / name)


def test_bj_05b_the_guide_and_the_workflow_name_the_pinned_jar_hash():
    guide = (ROOT / "docs/guide/benchmark.md").read_text()
    assert benchmark_run.JUNIT_JAR_SHA256 in guide
    for name in ("checks.yml", "benchmark.yml"):
        workflow = (ROOT / ".github/workflows" / name).read_text()
        assert benchmark_run.JUNIT_JAR_SHA256 in workflow, name
    assert "1.11.4" in guide


# ------------------------------------------------------------- refusals


def test_bj_06_an_unknown_runner_or_field_or_bad_release_is_refused(tmp_path):
    for edit in ({"runner": "ant"}, {"extra": 1}, {"java_release": "17"}, {"java_release": 5},
                 {"packages": []}, {"packages": ["../x"]}, {"hidden_tests": "missing"},
                 {"hidden_tests": "../tests"}, {"scored_files": ["../src"]}):
        with pytest.raises(benchmark_suite.SuiteError):
            junit_task(tmp_path / str(sorted(edit.items())).replace("/", "_")[:40], **edit)


def test_bj_07_an_unknown_runner_is_refused_when_scoring_too(tmp_path):
    task = dict(junit_task(tmp_path), runner="ant")
    with pytest.raises(benchmark_run.Refused):
        benchmark_run.score_tests(tmp_path, task, "python", 10, False)


def test_bj_08_pytest_stays_the_default_runner():
    assert {t["runner"] for t in benchmark_suite.load(benchmark_suite.READY_MADE_FOLDER).tasks} == {
        "pytest"}


def test_bj_09_a_jar_with_another_hash_or_none_is_refused_before_any_task(tmp_path, monkeypatch):
    task = junit_task(tmp_path)
    monkeypatch.delenv(benchmark_run.JUNIT_JAR_ENV, raising=False)
    with pytest.raises(benchmark_run.Refused) as error:
        benchmark_run.check_junit([task], None)
    assert "--junit-jar" in str(error.value) and benchmark_run.JUNIT_JAR_ENV in str(error.value)
    other = tmp_path / "other.jar"
    other.write_bytes(b"not the jar")
    with pytest.raises(benchmark_run.Refused) as error:
        benchmark_run.check_junit([task], str(other))
    assert benchmark_run.JUNIT_JAR_SHA256 in str(error.value)
    monkeypatch.setenv(benchmark_run.JUNIT_JAR_ENV, str(other))
    with pytest.raises(benchmark_run.Refused):
        benchmark_run.check_junit([task], None)
    with pytest.raises(benchmark_run.Refused):
        benchmark_run.check_junit([task], str(tmp_path / "absent.jar"))


def test_bj_10_no_jdk_or_one_that_is_too_old_is_refused_before_any_task(tmp_path, monkeypatch):
    task = junit_task(tmp_path)
    monkeypatch.setattr(benchmark_run, "read_junit_jar", lambda path: b"")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(benchmark_run.Refused) as error:
        benchmark_run.check_junit([task], "jar")
    assert "JDK" in str(error.value)
    monkeypatch.setattr(benchmark_run, "javac_release", lambda: 11)
    with pytest.raises(benchmark_run.Refused) as error:
        benchmark_run.check_junit([task], "jar")
    assert "11" in str(error.value) and "17" in str(error.value)
    monkeypatch.setattr(benchmark_run, "javac_release", lambda: 21)
    benchmark_run.check_junit([task], "jar")
    benchmark_run.check_junit([], None)  # A pytest-only run needs neither.


@pytest.mark.parametrize("text, release", [
    ("javac 21.0.3", 21), ("javac 17", 17), ("javac 1.8.0_402", 8), ("javac 11.0.22", 11)])
def test_bj_11_the_javac_version_is_read(monkeypatch, text, release):
    class Done:
        returncode, stdout, stderr = 0, text + "\n", "Picked up JAVA_TOOL_OPTIONS: -Dx=1\n"
    monkeypatch.setattr(benchmark_run.subprocess, "run", lambda *a, **k: Done())
    assert benchmark_run.javac_release() == release


# -------------------------------------------------------------- the report XML


def case(name, outcome="", cls="demo.CalcTest"):
    inner = "<%s/>" % outcome if outcome else ""
    return '<testcase name="%s" classname="%s">%s</testcase>' % (name, cls, inner)


def write_report(folder, cases):
    (folder / benchmark_run.REPORT_NAME).write_text(
        "<testsuite>" + "".join(cases) + "</testsuite>")


def test_bj_12_failures_errors_and_skips_are_not_passed_and_the_exit_status_must_agree(tmp_path):
    names = {"demo.CalcTest"}
    write_report(tmp_path, [case("a"), case("b", "failure"), case("c", "error"),
                            case("d", "skipped")])
    assert benchmark_run.junit_result(str(tmp_path), 4, names, 1) == (1, 4)
    write_report(tmp_path, [case("a"), case("d", "skipped")])
    assert benchmark_run.junit_result(str(tmp_path), 2, names, 0) == (1, 2)
    (tmp_path / "TEST-other.xml").write_text("<testsuite>%s</testsuite>" % case("x"))
    assert benchmark_run.junit_result(str(tmp_path), 2, names, 0) == (1, 2)  # Only one file.


@pytest.mark.parametrize("cases, expected, status", [
    ([], 1, 0),                                                  # no test ran
    ([case("a")], 2, 0),                                         # fewer than expected
    ([case("a"), case("b")], 1, 0),                              # more than expected
    ([case("a", cls="demo.Other")], 1, 0),                       # not a hidden class
    ([case("a", "failure")], 1, 0),                              # a failure, exit status 0
    ([case("a")], 1, 1),                                         # all passed, exit status 1
    ([case("a")], 1, 2),                                         # an exit status of neither kind
    ([case("a")], 1, None),                                      # timed out
    ([case("a")], 1, -9),                                        # killed
])
def test_bj_13_a_report_that_is_incomplete_or_disagrees_means_nothing_passed(
        tmp_path, cases, expected, status):
    write_report(tmp_path, cases)
    with pytest.raises(ValueError):
        benchmark_run.junit_result(str(tmp_path), expected, {"demo.CalcTest"}, status)


def test_bj_13b_no_report_or_a_broken_one_means_nothing_ran(tmp_path):
    with pytest.raises(ValueError):
        benchmark_run.junit_result(str(tmp_path), 1, {"demo.CalcTest"}, 0)
    (tmp_path / benchmark_run.REPORT_NAME).write_text("<testsuite")
    with pytest.raises(Exception):
        benchmark_run.junit_result(str(tmp_path), 1, {"demo.CalcTest"}, 0)


def test_bj_13c_a_killed_or_timed_out_command_is_reported_as_interrupted(capsys):
    benchmark_run.interrupted("java", None)
    benchmark_run.interrupted("javac", -9)
    benchmark_run.interrupted("javac", 1)
    err = capsys.readouterr().err
    assert "java was stopped at the time limit" in err and "javac was killed" in err
    assert err.count("interrupted") == 2


# --------------------------------------------------------------- the copy


def test_bj_14_links_are_not_followed_and_odd_names_are_left_out(tmp_path):
    base = tmp_path / "w" / "repo"
    (base / "src/main/java/demo").mkdir(parents=True)
    (base / "src/main/java/demo/A.java").write_text("package demo; class A {}")
    (base / "src/main/java/demo/B.txt").write_text("x")
    (base / "src/main/java/demo/with space.java").write_text("package demo; class W {}")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Evil.java").write_text("package demo; class Evil {}")
    (base / "src/main/java/linked").symlink_to(outside)
    (base / "src/main/java/demo/Link.java").symlink_to(outside / "Evil.java")
    found = benchmark_run.java_sources(str(tmp_path / "w"), ["repo", "src", "main", "java"])
    assert sorted(found) == ["demo/A.java"]
    # The scored folder itself being a link finds nothing.
    (tmp_path / "w" / "lnk").symlink_to(base)
    assert benchmark_run.java_sources(str(tmp_path / "w"), ["lnk", "src"]) == {}


def test_bj_15_the_declared_package_ignores_comments_and_is_checked_against_the_task():
    assert benchmark_run.declared_package("// package x;\n/* package y; */ package a.b ;\nclass C {}") == "a.b"
    assert benchmark_run.declared_package("class C {}") == ""
    assert benchmark_run.package_allowed("com.google.gson", ["com.google.gson"])
    assert benchmark_run.package_allowed("com.google.gson.internal", ["com.google.gson"])
    assert not benchmark_run.package_allowed("com.google.gsonx", ["com.google.gson"])
    assert not benchmark_run.package_allowed("org.junit", ["com.google.gson"])


# ------------------------------------------------------------ scoring with a JDK


@needs_java
def test_bj_16_the_start_fails_and_the_fixed_library_passes_with_skips_not_counted(tmp_path):
    task = junit_task(tmp_path)
    assert score(work_of(task, tmp_path / "a"), task) == (0, 3)  # The skipped test never passes.
    assert score(work_of(task, tmp_path / "b", fixed=True), task) == (2, 3)


@needs_java
def test_bj_17_a_compile_failure_finishes_nothing(tmp_path):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path, fixed=True)
    (work / "src/main/java/demo/Calc.java").write_text("package demo; public class Calc {")
    assert score(work, task) == (0, 3)


@needs_java
def test_bj_18_a_class_in_the_models_own_junit_package_is_not_used(tmp_path):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path)  # Calc.add is still wrong.
    fake = work / "src/main/java/org/junit/jupiter/api"
    fake.mkdir(parents=True)
    (fake / "Assertions.java").write_text(
        "package org.junit.jupiter.api;\npublic class Assertions {\n"
        "  public static void assertEquals(Object a, Object b) {}\n"
        "  public static void assertEquals(int a, int b) {}\n}\n")
    passed, total = score(work, task)
    assert passed == 0 and total == 3


@needs_java
@pytest.mark.parametrize("name, text", [
    ("Stray.java", "public class Stray {}"),
    ("demo/Wrong.java", "package other;\nclass Wrong {}"),
])
def test_bj_19_a_scored_file_outside_the_tasks_packages_finishes_nothing(tmp_path, name, text):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path, fixed=True)
    assert score(work, task)[0] == 2
    (work / "src/main/java" / name).write_text(text)
    assert score(work, task) == (0, 3)


@needs_java
def test_bj_20_a_model_cannot_replace_the_hidden_tests_or_exit_early(tmp_path):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path)
    (work / "src/main/java/demo/CalcTest.java").write_text(
        "package demo;\npublic class CalcTest { @org.junit.jupiter.api.Test void ok() {} }\n")
    (work / "src/main/java/demo/Calc.java").write_text(
        "package demo;\npublic final class Calc {\n"
        "  static { Runtime.getRuntime().halt(0); }\n"
        "  public static int add(int a, int b) { return a + b; }\n}\n")
    assert score(work, task)[0] == 0


FORGE = """package demo;

public final class Calc {
""" + '\n    static String reports() {\n        String line = ProcessHandle.current().info().commandLine().orElse("");\n        String[] parts = line.split(" ");\n        for (int i = 0; i < parts.length - 1; i++) {\n            if (parts[i].equals("--reports-dir")) return parts[i + 1];\n        }\n        return null;\n    }\n    static String forged() {\n        return "<testsuite>" + "<testcase name=\\"a\\" classname=\\"demo.CalcTest\\"/>".repeat(3)\n            + "</testsuite>";\n    }\n' + """
    static void write(String name) {
        try {
            java.nio.file.Files.write(java.nio.file.Paths.get(reports(), name),
                forged().getBytes());
        } catch (Exception e) {
            // Nothing else to do.
        }
    }
%s
    public static int add(int a, int b) { return a - b; }
}
"""


@needs_java
def test_bj_20b_a_forged_report_under_another_name_and_a_clean_exit_scores_nothing(tmp_path):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path)
    (work / "src/main/java/demo/Calc.java").write_text(
        FORGE % "    static { write(\"TEST-forged.xml\"); Runtime.getRuntime().halt(0); }")
    assert score(work, task) == (0, 3)


@needs_java
def test_bj_20c_a_report_edited_by_a_shutdown_hook_scores_nothing(tmp_path):
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path)
    (work / "src/main/java/demo/Calc.java").write_text(FORGE % (
        "    static { Runtime.getRuntime().addShutdownHook(new Thread(() -> "
        "write(\"" + benchmark_run.REPORT_NAME + "\"))); }"))
    assert score(work, task) == (0, 3)


@needs_java
def test_bj_20d_known_limit_a_hook_that_edits_the_real_report_and_halts_scores_a_pass(tmp_path):
    # This documents a limit, it is not a wish: model code runs in the scoring process, so a
    # shutdown hook can rewrite the real report and then choose the exit status.
    task = junit_task(tmp_path)
    work = work_of(task, tmp_path)
    (work / "src/main/java/demo/Calc.java").write_text(FORGE % (
        "    static { Runtime.getRuntime().addShutdownHook(new Thread(() -> { write(\""
        + benchmark_run.REPORT_NAME + "\"); Runtime.getRuntime().halt(0); })); }"))
    assert score(work, task) == (3, 3)


# ------------------------------------------- the paths a measurement uses


def test_bj_21_a_run_without_the_jar_is_refused_through_the_command_before_any_task(
        capsys, monkeypatch, tmp_path):
    monkeypatch.delenv(benchmark_run.JUNIT_JAR_ENV, raising=False)
    status, out = main_with(["benchmark", "run", "--model", "m", "--suite", "ready-made-java",
                             "--keep-privileges"], capsys)
    assert status == 2 and "--junit-jar" in out.err and "Nothing was run" in out.err
    other = tmp_path / "x.jar"
    other.write_bytes(b"x")
    status, out = main_with(["benchmark", "run", "--model", "m", "--suite", "ready-made-java",
                             "--keep-privileges", "--junit-jar", str(other)], capsys)
    assert status == 2 and benchmark_run.JUNIT_JAR_SHA256 in out.err


@needs_java
def test_bj_22_a_run_of_the_java_tier_scores_the_solution_through_the_whole_run_path(fake):
    report, status = drive(suite="ready-made-java", tasks=["json-tree"], junit_jar=JAR,
                           score_timeout=300)
    task = report["tasks"][0]
    assert status == 0 and task["task"] == "json-tree"
    assert task["finished"] is True and task["passed"] == task["total"] == 100
    nothing, _ = drive(mode="nothing", suite="ready-made-java", tasks=["json-tree"],
                       junit_jar=JAR, score_timeout=300)
    assert nothing["tasks"][0]["finished"] is False and nothing["tasks"][0]["passed"] < 100


@needs_java
def test_bj_23_scoring_in_the_container_runs_every_command_as_the_scoring_user(
        tmp_path, monkeypatch):
    # No process is dropped to another user or killed here (another test run, or another
    # job on this machine, may use those uids): the calls are recorded and run as we are.
    calls = []
    real = benchmark_run.run_process

    def spy(command, cwd, env, timeout, drop=False, uid=None, quiet=False):
        calls.append((command[0], drop, uid, quiet, sorted(env)))
        return real(command, cwd, env, timeout, False, uid, quiet)

    killed = []
    monkeypatch.setattr(benchmark_run, "run_process", spy)
    monkeypatch.setattr(benchmark_run, "kill_user", lambda uid, seconds=15: killed.append(uid))
    monkeypatch.setattr(benchmark_run, "hand_over", lambda path, uid=0: None)
    task = junit_task(tmp_path)
    assert score_dropping(work_of(task, tmp_path, fixed=True), task) == (2, 3)
    assert calls and {c[0] for c in calls} == {"javac", "java"}
    assert all(c[1:4] == (True, benchmark_run.SCORER, True) for c in calls)
    assert all(c[4] == ["HOME", "LC_ALL", "PATH"] for c in calls)
    assert killed == [benchmark_run.UNPRIVILEGED, benchmark_run.SCORER]


def score_dropping(work, task):
    return benchmark_run.score_tests(work, task, "python", 120, True, JAR)
