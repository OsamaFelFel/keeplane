"""The user-story end-to-end harness: its guard, its must-run check and its list."""

import json
import re
from pathlib import Path

import pytest

from tests.e2e import check_user_story_run as check

TESTS = Path(__file__).resolve().parents[1]
ROOT = TESTS.parent
SCREEN = TESTS / "browser-e2e"
CASES = TESTS / "e2e/user-story-cases.md"
MUST_RUN = TESTS / "e2e/user-story-must-run.txt"
CHECKS = ROOT / ".github/workflows/checks.yml"
# A fulfilled route, a recorded HAR, or a response built in the page's own code.
FORBIDDEN = re.compile(r"\bfulfill\b|routeFromHAR|new Response\(|Response\.json\(")
TITLE = re.compile(r"""\btest(?:\.\w+)?\(\s*(['"`])(.+?)\1""")
CASE_ID = re.compile(r"\b[A-Z]+(?:-[A-Z]+)*-\d+\b")


def screen_files():
    return sorted(
        path for path in SCREEN.rglob("*.ts") if "node_modules" not in path.parts
    )


def test_use_01_no_screen_file_fakes_an_answer():
    files = screen_files()
    assert files
    for path in files:
        text = path.read_text()
        assert not FORBIDDEN.search(text), f"{path.name} makes up an answer"
        if "createServer" in text:
            # A host stand-in serves the runner's paths, never Keeplane's API.
            assert "/api/" not in text, f"{path.name} builds a response for an API path"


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
        assert CASE_ID.match(title), f"A title starts with its case id: {title}"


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


def test_use_04_every_listed_case_has_a_test_a_row_and_no_other_does():
    listed = check.listed(MUST_RUN)
    cases = CASES.read_text()
    screen = "\n".join(
        title for path in screen_files() for _, title in TITLE.findall(path.read_text())
    )
    command = "\n".join(
        path.read_text() for path in (TESTS / "e2e").glob("test_user_story_*.py")
    )
    for case in listed:
        number = case.split("-")[1]
        assert re.search(rf"^\| {case} \|", cases, re.MULTILINE), f"{case} has no row"
        assert re.search(rf"^{case}\b", screen, re.MULTILINE) or re.search(
            rf"^def test_ee_{number}_", command, re.MULTILINE
        ), f"{case} has no test"
    found = set(re.findall(r"^(EE-\d+)\b", screen, re.MULTILINE)) | {
        f"EE-{n}" for n in re.findall(r"^def test_ee_(\d+)_", command, re.MULTILINE)
    }
    assert found == set(listed), "Every user-story test is in the must-run list"


def junit(*cases):
    body = "".join(
        f'<testcase classname="tests.e2e.test_user_story_x" name="{name}">{inner}</testcase>'
        for name, inner in cases
    )
    return f"<testsuites><testsuite>{body}</testsuite></testsuites>"


def playwright(*cases):
    specs = [
        {"title": title, "tests": [{"status": status, "results": [{"status": status}]}]}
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
