"""The user-story end-to-end harness: its guard, its must-run check and its list."""

import json
import re
import sys
from pathlib import Path

import pytest

from tests.e2e import check_user_story_run as check

TESTS = Path(__file__).resolve().parents[1]
ROOT = TESTS.parent
SCREEN = TESTS / "browser-e2e"
CASES = TESTS / "e2e/user-story-cases.md"
MUST_RUN = TESTS / "e2e/user-story-must-run.txt"
# The cases that need an install with personal-data detection: their specs are
# under browser-e2e/detection and only the live-e2e-detection job runs them.
MUST_RUN_DETECTION = TESTS / "e2e/user-story-must-run-detection.txt"
# Screen tests that are not user stories: cases AR-NN, their own list. Those of
# removal, and the admin's gateway connection (screen-ar-).
REMOVAL = TESTS / "e2e/removal-must-run.txt"
AR_FILES = ("removal-ar-", "screen-ar-")
DETECTION = SCREEN / "detection"
WORKFLOW = ROOT / ".github/workflows/live-preview.yml"
CHECKS = ROOT / ".github/workflows/checks.yml"
# A fulfilled route, a recorded HAR, or a response built in the page's own code.
FORBIDDEN = re.compile(
    r"fulfill|routeFromHAR|\w*[rR]oute\w*\.fetch\(|new Response\(|Response\.json\(|addInitScript"
    r"|\.continue\(\s*[^)\s]|\[\s*['\"`]\w*ful"
    r"|['\"`]ful['\"`]\s*\+"
    r"|\btest\.(?:fail|fixme|skip|only|slow)\b|\.only\(|test\.describe\.(?:only|skip|fixme)"
)
# A host server may only be a stand-in provider or the holding proxy.
SERVERS = {"support/holding-proxy.ts", "support/runner.ts"}
SERVER = re.compile(r"createServer|\.listen\(")
# Python tests of this family may not stub what Keeplane answers.
STUBBING = re.compile(
    r"monkeypatch|unittest\.mock|\bpatch\(|\bmock\b|responses|requests_mock", re.I
)
EXTENSIONS = ("*.ts", "*.js", "*.mjs", "*.cjs")
TITLE = re.compile(r"""\btest(?:\.\w+)?\(\s*(['"`])(.+?)\1""")


def screen_files(directory=SCREEN):
    return sorted(
        path
        for pattern in EXTENSIONS
        for path in directory.rglob(pattern)
        if "node_modules" not in path.parts
    )


def violations(directory=SCREEN):
    """What the text rules find in a screen-test folder, as readable lines."""
    found = []
    for path in screen_files(directory):
        text = path.read_text()
        relative = path.relative_to(directory).as_posix()
        if FORBIDDEN.search(text):
            found.append(f"{relative} makes up an answer")
        if SERVER.search(text):
            if relative not in SERVERS:
                found.append(f"{relative} starts a server")
            elif "/api/" in text:
                found.append(f"{relative} builds a response for an API path")
    return found


def COMMAND_FILES():
    return sorted((TESTS / "e2e").glob("test_user_story_*.py"))


def test_use_01_no_screen_file_fakes_an_answer():
    assert screen_files()
    assert violations() == []
    for path in COMMAND_FILES():
        assert not STUBBING.search(path.read_text()), f"{path.name} stubs an answer"
    assert COMMAND_FILES()


def test_use_02_spec_titles_cite_no_id_that_ci_drops():
    pattern = re.search(r"--grep-invert '([^']+)'", CHECKS.read_text())
    assert pattern, "checks.yml no longer has a --grep-invert list"
    dropped = re.compile(pattern.group(1))
    titles = [
        title for path in screen_files() for _, title in TITLE.findall(path.read_text())
    ]
    assert titles
    for title in titles:
        assert not dropped.search(title), title
        assert re.match(r"(?:EE|AR)-\d{2}: ", title), (
            f"A title starts with EE-NN: or AR-NN: {title}"
        )


def test_use_02b_no_recording_is_kept_of_what_a_test_types():
    """Recordings are off for the whole project and no spec turns them on."""
    config = (SCREEN / "playwright.config.ts").read_text()
    assert re.search(r"^\s*trace:\s*'off',", config, re.MULTILINE)
    assert not re.search(r"\b(?:video|screenshot):", config)
    for path in screen_files():
        if path.name == "playwright.config.ts":
            continue
        text = path.read_text()
        assert not re.search(r"\btrace\b|\bvideo\b|\.tracing\b", text), path.name
        assert "test.use(" not in text, f"{path.name} changes an option for the file"
    workflow = (ROOT / ".github/workflows/live-preview.yml").read_text()
    assert workflow.count('PLAYWRIGHT_NO_COPY_PROMPT: "1"') == workflow.count(
        "npx playwright test"
    )
    assert workflow.count("!test-results/browser-e2e/**/trace.zip") == 2
    assert workflow.count("!test-results/browser-e2e/**/error-context.md") == 2


def test_use_03_other_browser_runs_cannot_pick_up_these_specs():
    config = (TESTS / "browser/playwright.config.ts").read_text()
    assert "testDir: '.'" in config
    assert not list((TESTS / "browser").rglob("ee-*.spec.ts"))
    assert (SCREEN / "playwright.config.ts").is_file()
    assert (SCREEN / "package-lock.json").is_file()
    for other in (
        ROOT / "tests/run_regression.py",
        TESTS / "e2e/test_existing_gateway_browser.py",
        CHECKS,
    ):
        assert "browser-e2e" not in other.read_text(), other.name


def titles_of(files):
    return "\n".join(
        title for path in files for _, title in TITLE.findall(path.read_text())
    )


def in_detection(path):
    return DETECTION in path.parents


def detection_command(path):
    """A command-side test that needs the detection install (marker `detection`)."""
    return path.name.startswith("test_user_story_detection_")


def test_use_04_every_listed_case_has_a_test_a_row_and_no_other_does():
    listed = check.listed(MUST_RUN)
    detection_listed = check.listed(MUST_RUN_DETECTION)
    assert not set(listed) & set(detection_listed), "A case is in both lists"
    cases = CASES.read_text()
    screen = titles_of(path for path in screen_files() if not in_detection(path))
    detection = titles_of(path for path in screen_files() if in_detection(path))
    command = "\n".join(
        path.read_text() for path in COMMAND_FILES() if not detection_command(path)
    )
    detection_command_text = "\n".join(
        path.read_text() for path in COMMAND_FILES() if detection_command(path)
    )
    for case in listed + detection_listed:
        assert re.search(rf"^\| {case} \|", cases, re.MULTILINE), f"{case} has no row"
    for case in listed:
        number = case.split("-")[1]
        assert re.search(rf"^{case}\b", screen, re.MULTILINE) or re.search(
            rf"^def test_ee_{number}_", command, re.MULTILINE
        ), f"{case} has no test"
    for case in detection_listed:
        number = case.split("-")[1]
        assert re.search(rf"^{case}\b", detection, re.MULTILINE) or re.search(
            rf"^def test_ee_{number}_", detection_command_text, re.MULTILINE
        ), f"{case} has no test"
    found = set(re.findall(r"^(EE-\d+)\b", screen, re.MULTILINE)) | {
        f"EE-{n}" for n in re.findall(r"^def test_ee_(\d+)_", command, re.MULTILINE)
    }
    assert found == set(listed), "Every user-story test is in the must-run list"
    assert set(re.findall(r"^(EE-\d+)\b", detection, re.MULTILINE)) | {
        f"EE-{n}"
        for n in re.findall(
            r"^def test_ee_(\d+)_", detection_command_text, re.MULTILINE
        )
    } == set(detection_listed), "Every detection test is in the detection list only"


def test_use_04b_the_detection_specs_are_kept_out_of_the_plain_run():
    base = (SCREEN / "playwright.config.ts").read_text()
    other = (SCREEN / "playwright.detection.config.ts").read_text()
    assert "testIgnore: ['detection/**']" in base
    assert "testMatch: 'detection/**/*.spec.ts'" in other
    assert re.search(r"\.\.\.base\b", other), "It starts from the base config"
    assert "from './playwright.config'" in other
    assert not re.search(
        r"\buse:|outputDir|reporter|retries|workers|fullyParallel|timeout", other
    ), "It changes none of these"
    for pinned in ("retries: 0", "workers: 1", "fullyParallel: false"):
        assert pinned in base, pinned
    assert list(DETECTION.glob("ee-*.spec.ts")), "There are detection specs"
    assert not list(SCREEN.glob("ee-3[1236]-*")), (
        "No detection spec is outside detection/"
    )


def job(name):
    """The text of one job of the live preview workflow."""
    text = WORKFLOW.read_text()
    start = text.index(f"\n  {name}:\n")
    following = re.search(r"\n  [a-z][\w-]*:\n", text[start + 1 :])
    return text[start : start + 1 + following.start()] if following else text[start:]


def test_use_04c_each_job_runs_and_requires_only_its_own_cases():
    command, screen = job("live-e2e-command"), job("live-e2e-screen")
    detecting = job("live-e2e-detection")
    assert "\n  live-e2e:\n" not in WORKFLOW.read_text(), "The one job is split"
    for plain in (command, screen):
        assert "user-story-must-run.txt" in plain
        assert "user-story-must-run-detection" not in plain
        assert "playwright.detection.config.ts" not in plain
        assert "--project" not in plain
        assert "test_user_story_detection_" not in plain
        assert "timeout-minutes: 45" in plain
        assert "continue-on-error" not in plain
        assert "secrets." not in plain
        assert "KEEPLANE_PERSONAL_DATA_DETECTION" not in plain
        assert "python3 deploy/local/up.py" in plain
    # The command job: runtime, the pinned container, the command tests only.
    assert '-m "live and user_story and not detection"' in command
    assert "--side command --junit" in command and "--playwright" not in command
    assert "Download and check the pinned coding runtime" in command
    assert "playwright" not in command
    assert "live-e2e-command-${{ github.sha }}" in command
    # The screen job: the base Playwright config only, no runtime, no container.
    assert "--side screen --playwright" in screen and "--junit" not in screen
    assert "--also tests/e2e/removal-must-run.txt" in screen
    assert "removal-must-run" not in command and "removal-must-run" not in detecting
    assert "npx playwright test --reporter=list,json" in screen
    assert "pytest" not in screen and "docker run" not in screen
    assert "Download and check the pinned coding runtime" not in screen
    assert "live-e2e-screen-${{ github.sha }}" in screen
    assert "!test-results/browser-e2e/**/trace.zip" in screen
    assert "!test-results/browser-e2e/**/error-context.md" in screen
    # The detection job is as it was.
    assert "user-story-must-run-detection.txt" in detecting
    assert "user-story-must-run.txt" not in detecting
    assert "--config=playwright.detection.config.ts" in detecting
    assert '-m "live and user_story and detection"' in detecting
    assert "tests/e2e/test_detection_probe_*.py" in detecting
    assert "test_user_story_detection_" not in detecting
    assert "--junit" in detecting and "--playwright" in detecting
    assert "--side" not in detecting
    assert "timeout-minutes: 60" in detecting
    assert "continue-on-error: true" in detecting
    assert "secrets." not in detecting
    assert "KEEPLANE_PERSONAL_DATA_DETECTION" in detecting


def test_use_04d_every_listed_case_is_claimed_by_exactly_one_side():
    sides = check.claimed(TESTS)
    listed = check.listed(MUST_RUN)
    assert sides["command"] and sides["screen"]
    assert not sides["command"] & sides["screen"], "A case has a test on both sides"
    per_side, problems = check.split(listed, sides)
    assert problems == []
    assert sorted(per_side["command"] + per_side["screen"]) == sorted(listed)
    assert not set(per_side["command"]) & set(per_side["screen"])
    assert not (sides["command"] | sides["screen"]) & set(
        check.listed(MUST_RUN_DETECTION)
    ), "A detection case is claimed by a plain side"


def side_tree(tmp_path, command=(), screen=()):
    (tmp_path / "e2e").mkdir()
    (tmp_path / "browser-e2e").mkdir()
    for number in command:
        (tmp_path / "e2e" / f"test_user_story_ee_{number}_x.py").write_text(
            f"def test_ee_{number}_x():\n    pass\n"
        )
    for number in screen:
        (tmp_path / "browser-e2e" / f"ee-{number}-x.spec.ts").write_text(
            f"test('EE-{number}: x', async () => {{}})\n"
        )
    return tmp_path


def test_use_04e_a_case_no_side_claims_fails_a_job_and_does_not_vanish(
    tmp_path, reports
):
    sides = check.claimed(side_tree(tmp_path, command=["09"], screen=["10"]))
    assert sides == {"command": {"EE-09"}, "screen": {"EE-10"}}
    # EE-11 is listed and no test holds it: both jobs fail on it.
    for side, expected in (("command", "09"), ("screen", "10")):
        paths = reports(
            ["EE-09", "EE-10", "EE-11"],
            junit(("test_ee_09_x", "")) if side == "command" else None,
            playwright(("EE-10: a", "expected")) if side == "screen" else None,
        )
        assert (
            check.main(
                [str(paths["list"]), "--side", side, "--tests-dir", str(tmp_path)]
                + (["--junit", str(paths["junit"])] if "junit" in paths else [])
                + (
                    ["--playwright", str(paths["playwright"])]
                    if "playwright" in paths
                    else []
                )
            )
            == 1
        ), side
    # A case with a test on both sides fails too.
    both = tmp_path / "both"
    both.mkdir()
    twice = side_tree(both, command=["09"], screen=["09"])
    assert check.split(["EE-09"], check.claimed(twice))[1]


def test_use_04f_removing_a_case_from_one_side_fails_that_job(tmp_path, reports):
    root = side_tree(tmp_path, command=["09"], screen=["10", "11"])
    paths = reports(
        ["EE-09", "EE-10", "EE-11"],
        junit(("test_ee_09_x", "")),
        playwright(("EE-10: a", "expected"), ("EE-11: b", "expected")),
    )

    def both_sides():
        return [
            check.main(
                [
                    str(paths["list"]),
                    "--side",
                    "command",
                    "--junit",
                    str(paths["junit"]),
                ]
                + ["--tests-dir", str(root)]
            ),
            check.main(
                [str(paths["list"]), "--side", "screen", "--playwright"]
                + [str(paths["playwright"]), "--tests-dir", str(root)]
            ),
        ]

    assert both_sides() == [0, 0]
    # Control: the screen side loses EE-11 (its spec is deleted).
    (root / "browser-e2e" / "ee-11-x.spec.ts").unlink()
    assert both_sides() == [1, 1], "EE-11 is listed and run by no test file"


def junit(*cases):
    body = "".join(
        f'<testcase classname="tests.e2e.test_user_story_x" name="{name}">{inner}</testcase>'
        for name, inner in cases
    )
    return f"<testsuites><testsuite>{body}</testsuite></testsuites>"


def playwright(*cases):
    specs = [
        {
            "title": title,
            "tests": [
                {
                    "status": status,
                    "expectedStatus": "passed",
                    "results": [
                        {"status": "passed" if status == "expected" else status}
                    ],
                }
            ],
        }
        for title, status in cases
    ]
    return json.dumps({"suites": [{"specs": [], "suites": [{"specs": specs}]}]})


@pytest.fixture
def reports(tmp_path):
    def write(listed, xml=None, screen=None):
        (tmp_path / "list.txt").write_text("\n".join(listed) + "\n")
        paths = {"list": tmp_path / "list.txt"}
        if xml is not None:
            (tmp_path / "j.xml").write_text(xml)
            paths["junit"] = tmp_path / "j.xml"
        if screen is not None:
            (tmp_path / "p.json").write_text(screen)
            paths["playwright"] = tmp_path / "p.json"
        return paths

    return write


def run(paths):
    arguments = [str(paths["list"])]
    if "junit" in paths:
        arguments += ["--junit", str(paths["junit"])]
    if "playwright" in paths:
        arguments += ["--playwright", str(paths["playwright"])]
    return check.main(arguments)


def test_use_05_the_check_passes_when_every_listed_case_passed(reports):
    paths = reports(
        ["EE-09", "EE-10"],
        junit(("test_ee_09_no_models_yet", "")),
        playwright(("EE-10: picks", "expected")),
    )
    assert run(paths) == 0


@pytest.mark.parametrize(
    "xml, screen",
    [
        (junit(("test_ee_09_x", "<skipped/>")), playwright(("EE-10: a", "expected"))),
        (junit(("test_ee_09_x", "<failure/>")), playwright(("EE-10: a", "expected"))),
        (junit(("test_ee_09_x", "")), playwright(("EE-10: a", "flaky"))),
        (junit(("test_ee_09_x", "")), playwright(("EE-10: a", "skipped"))),
        (
            junit(("test_ee_09_x", "")),
            playwright(("EE-10: a", "expected"), ("EE-10: b", "unexpected")),
        ),
        (junit(("test_ee_09_x", "")), playwright()),
        (
            junit(("test_ee_09_x", ""), ("test_ee_11_x", "")),
            playwright(("EE-10: a", "expected")),
        ),
    ],
)
def test_use_06_the_check_fails_on_a_skipped_failed_missing_or_unlisted_case(
    reports, xml, screen
):
    assert run(reports(["EE-09", "EE-10"], xml, screen)) == 1


def test_use_07_the_check_fails_on_a_missing_report_or_an_empty_list(reports):
    paths = reports(["EE-09"], junit(("test_ee_09_x", "")))
    paths["playwright"] = paths["list"].with_name("absent.json")
    assert run(paths) == 1
    assert run(reports([], junit(("test_ee_09_x", "")))) == 1


def test_use_08_every_command_test_is_named_for_its_case_and_marked():
    import ast

    for path in COMMAND_FILES():
        tree = ast.parse(path.read_text())
        names = [
            n.name
            for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name.startswith("test")
        ]
        assert names, path.name
        for name in names:
            assert re.match(r"test_ee_\d{2}_", name), f"{path.name}: {name}"
        assert "pytest.mark.user_story" in path.read_text(), path.name
        # The marker `detection` is on the detection tests and on no other.
        assert ("pytest.mark.detection" in path.read_text()) == detection_command(
            path
        ), path.name


def test_use_09_the_docker_group_does_not_collect_a_user_story_test():
    import subprocess

    source = (ROOT / "tests/run_regression.py").read_text()
    group = re.search(
        r'"docker": pytest_group\(.*?\),\n        "kind"', source, re.S
    ).group(0)
    expression = re.search(r'"(not kubernetes[^"]*)"', group).group(1)
    assert "not user_story" in expression
    kind = re.search(
        r'"kind": pytest_group\(.*?\),\n        "deployments"', source, re.S
    ).group(0)
    assert "not user_story" in kind
    listed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/e2e",
            "-m",
            expression,
            "--collect-only",
            "-q",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert "::" in listed and "test_user_story_" not in listed


def test_use_10_the_job_selects_the_user_story_tests_by_their_marker():
    text = WORKFLOW.read_text()
    assert text.count('-m "live and user_story') == 2
    assert text.count('-m "live and user_story and not detection"') == 1
    assert text.count('-m "live and user_story and detection"') == 1
    assert "detection:" in (ROOT / "pytest.ini").read_text()


def passing():
    return {
        "status": "expected",
        "expectedStatus": "passed",
        "results": [{"status": "passed"}],
    }


def screen_report(*tests):
    specs = [{"title": title, "tests": [test]} for title, test in tests]
    return json.dumps({"suites": [{"specs": specs}]})


@pytest.mark.parametrize(
    "test",
    [
        # test.fail() that fails: expected, but expected to fail
        {
            "status": "expected",
            "expectedStatus": "failed",
            "results": [{"status": "failed"}],
        },
        # passed only on a retry
        {
            "status": "flaky",
            "expectedStatus": "passed",
            "results": [{"status": "failed"}, {"status": "passed"}],
        },
        # judged as expected but the last try did not pass
        {
            "status": "expected",
            "expectedStatus": "passed",
            "results": [{"status": "failed"}],
        },
        {"status": "expected", "expectedStatus": "passed", "results": []},
    ],
)
def test_use_11_the_check_does_not_count_an_expected_failure_as_a_pass(reports, test):
    paths = reports(["EE-10"], None, screen_report(("EE-10: a", test)))
    assert run(paths) == 1
    assert run(reports(["EE-10"], None, screen_report(("EE-10: a", passing())))) == 0


def test_use_12_the_check_fails_a_test_with_no_case_id(reports):
    paths = reports(
        ["EE-10"],
        junit(("test_other_thing", "")),
        screen_report(("EE-10: a", passing()), ("BR-12: b", passing())),
    )
    assert run(paths) == 1
    odd = reports(
        ["EE-10"], junit(("test_ee_9_bad", "")), screen_report(("EE-10: a", passing()))
    )
    assert run(odd) == 1


@pytest.mark.parametrize(
    "name, text",
    [
        (
            "support/stub.mjs",
            "import http from 'node:http'\nhttp.createServer(() => {})\n",
        ),
        ("support/stub.js", "require('http').createServer(() => {})\n"),
        ("support/stub.cjs", "server.listen(3000)\n"),
        ("support/stub.ts", "await page.route('**', r => r.fulfill({}))\n"),
        ("support/other.mjs", "await route.fetch()\n"),
        # a server is allowed only at its own relative path
        ("holding-proxy.ts", "createServer(() => {})\n"),
        ("support/runner.ts", "createServer(() => {})\nconst a = '/api/x'\n"),
    ],
)
def test_use_13_the_guard_sees_every_script_kind_and_path(tmp_path, name, text):
    (tmp_path / "package-lock.json").write_text("{}")
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_text(text)
    assert violations(tmp_path)


def test_use_14_the_guard_allows_the_two_stand_in_servers(tmp_path):
    (tmp_path / "support").mkdir()
    for name in ("holding-proxy.ts", "runner.ts"):
        (tmp_path / "support" / name).write_text("createServer(() => {})\n")
    assert violations(tmp_path) == []


def test_use_15_each_list_is_checked_on_its_own(reports):
    passed = playwright(("EE-31: a", "expected"), ("EE-36: b", "expected"))
    assert run(reports(["EE-31", "EE-36"], None, passed)) == 0
    # A detection case in the plain run is a case that is not listed there.
    assert (
        run(
            reports(
                ["EE-10"],
                None,
                playwright(("EE-10: a", "expected"), ("EE-31: b", "expected")),
            )
        )
        == 1
    )
    # A detection case that did not run, or was skipped, fails its own job.
    assert (
        run(reports(["EE-31", "EE-36"], None, playwright(("EE-31: a", "expected"))))
        == 1
    )
    assert run(reports(["EE-31"], None, playwright(("EE-31: a", "skipped")))) == 1


def test_use_16_the_detection_probe_is_no_case_and_the_check_ignores_it(tmp_path):
    probe = TESTS / "e2e/test_detection_probe_command.py"
    text = probe.read_text()
    assert "pytest.mark.detection" in text and "pytest.mark.user_story" in text
    assert not re.search(r"^def test_ee_", text, re.MULTILINE)
    assert "test_user_story" not in probe.name
    # Held-back recording is asserted off before it is turned on.
    assert "held-back recording is off at the start" in text
    # A junit report holding only the probe's result gives the check no case.
    report = tmp_path / "probe.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.e2e.test_detection_probe_command"'
        ' name="test_probe_which_rule_holds_the_requests_of_a_task"/></testsuite></testsuites>'
    )
    assert check.junit_results(report) == []


def removal_titles():
    return [
        title
        for path in screen_files()
        if not in_detection(path)
        for _, title in TITLE.findall(path.read_text())
        if title.startswith("AR-")
    ]


def test_use_17_every_removal_case_is_listed_has_a_test_and_a_row_and_no_other_does():
    listed = check.listed(REMOVAL, check.EXTRA_ID)
    assert listed
    assert not set(listed) & set(check.listed(MUST_RUN)), "An AR case is in the EE list"
    assert not set(listed) & set(check.listed(MUST_RUN_DETECTION))
    cases = CASES.read_text()
    found = {re.match(r"(AR-\d+):", title).group(1) for title in removal_titles()}
    assert found == set(listed), "Every AR test is listed and every listed case has one"
    for case in listed:
        row = case_row(cases, case)
        assert row and len(row) == 5 and all(len(c) > 3 for c in row), (
            f"{case} has no whole row"
        )
    # They are not user stories: none is claimed as one, and their files sort
    # after every ee- spec so the model they use is removed last.
    assert not found & (
        check.claimed(TESTS)["screen"] | check.claimed(TESTS)["command"]
    )
    files = sorted(path.name for path in SCREEN.glob("*.spec.ts"))
    names = [name for name in files if name.startswith(AR_FILES)]
    assert names and files[-len(names) :] == names
    for path in [path for path in screen_files() if path.name.startswith(AR_FILES)]:
        assert not re.search(
            r"EE-\d", " ".join(t for _, t in TITLE.findall(path.read_text()))
        )


def removal_run(reports, listed, also, *cases, with_list=True):
    paths = reports(listed, None, playwright(*cases))
    (paths["list"].parent / "also.txt").write_text("\n".join(also) + "\n")
    arguments = [str(paths["list"]), "--playwright", str(paths["playwright"])]
    if with_list:
        arguments += ["--also", str(paths["list"].parent / "also.txt")]
    return check.main(arguments)


def test_use_18_the_removal_list_is_checked_with_the_user_story_list(reports):
    ran = [("EE-10: a", "expected"), ("AR-01: b", "expected"), ("AR-02: c", "expected")]
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *ran) == 0
    # A removal case that did not run, was skipped or failed fails the check.
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *ran[:2]) == 1
    skipped = [ran[0], ran[1], ("AR-02: c", "skipped")]
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *skipped) == 1
    flaky = [ran[0], ran[1], ("AR-02: c", "flaky")]
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *flaky) == 1


def test_use_19_an_unlisted_or_unnamed_case_still_fails_with_the_removal_list(reports):
    ran = [("EE-10: a", "expected"), ("AR-01: b", "expected")]
    # A removal case that ran but is in neither list.
    assert removal_run(reports, ["EE-10"], ["AR-02"], *ran) == 1
    assert removal_run(reports, ["EE-10"], ["AR-01"], *ran) == 0
    # Without the removal list, a removal case is a case that is not listed.
    assert removal_run(reports, ["EE-10"], ["AR-01"], *ran, with_list=False) == 1
    # A user-story case that is not in its own list still fails, with or without it.
    more = [*ran, ("EE-11: c", "expected")]
    assert removal_run(reports, ["EE-10"], ["AR-01"], *more) == 1
    # A title with neither prefix still fails.
    other = [*ran, ("BR-12: c", "expected")]
    assert removal_run(reports, ["EE-10"], ["AR-01"], *other) == 1
    # A listed user-story case that did not run fails even though the removal cases passed.
    assert removal_run(reports, ["EE-10", "EE-11"], ["AR-01"], *ran) == 1


def test_use_20_the_two_lists_take_only_their_own_ids(tmp_path, reports):
    mixed = tmp_path / "mixed.txt"
    mixed.write_text("AR-01\n")
    with pytest.raises(ValueError):
        check.listed(mixed)
    mixed.write_text("EE-10\n")
    with pytest.raises(ValueError):
        check.listed(mixed, check.EXTRA_ID)
    paths = reports(["AR-01"], None, playwright(("AR-01: a", "expected")))
    with pytest.raises(ValueError):
        run(paths)
    # The command side never takes the removal list.
    junit_path = tmp_path / "j.xml"
    junit_path.write_text(junit(("test_ee_09_x", "")))
    also = tmp_path / "also.txt"
    also.write_text("AR-01\n")
    listing = tmp_path / "ee.txt"
    listing.write_text("EE-09\n")
    arguments = [str(listing), "--junit", str(junit_path), "--also", str(also)]
    assert check.main([*arguments, "--side", "command"]) == 0


def test_use_21_the_summary_line_counts_listed_cases_and_only_listed_cases_as_ran(
    reports, capsys
):
    ran = [("EE-10: a", "expected"), ("AR-01: b", "expected"), ("AR-02: c", "expected")]
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *ran) == 0
    first = capsys.readouterr().out.strip()
    assert first == "1 user-story cases and 2 removal cases listed, 3 ran", first
    # A case that ran and is not listed fails the check and is not counted as ran.
    more = [*ran, ("EE-11: d", "expected")]
    assert removal_run(reports, ["EE-10"], ["AR-01", "AR-02"], *more) == 1
    assert capsys.readouterr().out.strip() == first
    # Without a removal list the line names user-story cases only.
    paths = reports(["EE-10"], None, playwright(("EE-10: a", "expected")))
    assert run(paths) == 0
    assert capsys.readouterr().out.strip() == "1 user-story cases listed, 1 ran"


def test_use_22_a_title_prefix_belongs_to_its_own_kind_of_file():
    for path in screen_files():
        for _, title in TITLE.findall(path.read_text()):
            if title.startswith("AR-"):
                assert path.name.startswith(AR_FILES), (
                    f"{path.name} has an AR title"
                )
            if title.startswith("EE-"):
                assert path.name.startswith("ee-"), f"{path.name} has an EE title"


def case_row(text, case):
    """The cells of a case's row in the cases file, or None."""
    found = re.search(rf"^\| {case} \|.*$", text, re.MULTILINE)
    return (
        None
        if not found
        else [c.strip() for c in found.group(0).strip("|").split(" | ")]
    )


def test_use_23_a_removal_row_is_a_real_row():
    cases = CASES.read_text()
    for case in check.listed(REMOVAL, check.EXTRA_ID):
        cells = case_row(cases, case)
        assert cells is not None and len(cells) == 5, f"{case} has no whole row"
        # id, spec scenarios, starts at, what it does, pass rule: none empty.
        assert all(len(cell) > 3 for cell in cells), f"{case} has an empty cell"
    assert case_row("| AR-09 | a |  | c | d |", "AR-09")[2] == ""
    assert case_row("no row here", "AR-09") is None
