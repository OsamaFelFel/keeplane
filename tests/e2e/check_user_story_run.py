"""Fail unless every user-story case in the must-run list ran and passed.

Reads the list (one case id per line, `EE-NN`), the pytest JUnit report of the
command side and the Playwright JSON report of the screen side. A listed case
that has no result, or any result that is skipped, failed or flaky, fails. So
does a case that ran but is not listed, so a new test cannot be forgotten.

    python3 tests/e2e/check_user_story_run.py LIST --junit FILE... --playwright FILE...

A second list of screen tests that are not user stories (ids `AR-NN`, titled
`AR-NN:` in a spec) is given with `--also LIST`. Those cases must all run and
pass in the same report, and the check still fails a case that is in neither
list. The list of `EE-NN` cases takes no `AR-NN` and the other way round.

With `--side command` or `--side screen` the job checks only the cases whose
test is on that side, found in the test files themselves (a `test_ee_NN_`
function in tests/e2e/test_user_story_*.py, or a spec titled `EE-NN:` under
tests/browser-e2e, outside the detection folder). A listed case that no test
claims, or that both sides claim, fails the check on either side, so the two
halves together are always the whole list.
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SPEC_TITLE = re.compile(r"""\btest(?:\.\w+)?\(\s*(['"`])(EE-\d{2,}):""")
COMMAND_DEF = re.compile(r"^def test_ee_(\d+)_", re.MULTILINE)
HERE = Path(__file__).resolve().parent
SIDES = ("command", "screen")
ID = re.compile(r"^EE-\d{2,}$")
SCREEN_TITLE = re.compile(r"^((?:EE|AR)-\d{2}):")
EXTRA_ID = re.compile(r"^AR-\d{2,}$")
COMMAND_NAME = re.compile(r"^test_ee_(\d{2})_")


def listed(path, pattern=ID):
    ids = [line.strip() for line in Path(path).read_text().splitlines() if line.strip()]
    for case in ids:
        if not pattern.match(case):
            raise ValueError(f"Not a case id: {case}")
    if len(ids) != len(set(ids)):
        raise ValueError("A case is listed twice")
    return ids


def claimed(tests_dir=HERE.parent):
    """The case ids each side's tests claim, read from the test files.

    The command side is the test_user_story_*.py files (not the detection
    ones); the screen side is the specs outside the detection folder.
    """
    command, screen = set(), set()
    for path in (tests_dir / "e2e").glob("test_user_story_*.py"):
        if not path.name.startswith("test_user_story_detection_"):
            command |= {f"EE-{n}" for n in COMMAND_DEF.findall(path.read_text())}
    folder = tests_dir / "browser-e2e"
    for pattern in ("*.ts", "*.js", "*.mjs", "*.cjs"):
        for path in folder.rglob(pattern):
            if (
                "node_modules" in path.parts
                or "detection" in path.relative_to(folder).parts[:-1]
            ):
                continue
            screen |= {title for _, title in SPEC_TITLE.findall(path.read_text())}
    return {"command": command, "screen": screen}


def split(must_run, sides):
    """(listed cases per side, lines for cases no side or both sides claim)."""
    lines = []
    for case in must_run:
        owners = [side for side in SIDES if case in sides[side]]
        if len(owners) != 1:
            lines.append(
                f"{case} is claimed by "
                + (" and ".join(owners) if owners else "neither side")
                + ": it must belong to exactly one"
            )
    return {
        side: [case for case in must_run if case in sides[side]] for side in SIDES
    }, lines


def junit_results(path):
    """(case id, outcome) for each pytest test whose name starts test_ee_NN."""
    results = []
    for case in ET.parse(path).iter("testcase"):
        name = case.get("name", "")
        found = COMMAND_NAME.match(name)
        if not found and "test_user_story" not in case.get("classname", ""):
            continue
        outcome = "passed"
        if case.find("skipped") is not None:
            outcome = "skipped"
        elif case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        # A test of this family not named test_ee_NN_ has no case id.
        results.append(
            (f"EE-{found.group(1)}" if found else "UNNAMED " + name, outcome)
        )
    return results


def playwright_results(path):
    """(case id, outcome) for each Playwright test whose title starts EE-NN."""
    results = []

    def walk(suite):
        for spec in suite.get("specs", []):
            title = spec.get("title", "")
            found = SCREEN_TITLE.match(title)
            case = found.group(1) if found else "UNNAMED " + title
            for test in spec.get("tests", []):
                last = (test.get("results") or [{}])[-1].get("status")
                # Passed means: expected to pass, the last try passed, and the
                # run judged it as expected. A test.fail() that fails is not one.
                ok = (
                    test.get("status") == "expected"
                    and test.get("expectedStatus") == "passed"
                    and last == "passed"
                )
                skipped = test.get("status") == "skipped" or last == "skipped"
                results.append(
                    (case, "passed" if ok else "skipped" if skipped else "failed")
                )
        for child in suite.get("suites", []):
            walk(child)

    for suite in json.loads(Path(path).read_text()).get("suites", []):
        walk(suite)
    return results


def problems(must_run, results):
    """The reasons the run is not good enough, one line each."""
    found = {}
    for case, outcome in results:
        found.setdefault(case, []).append(outcome)
    lines = []
    for case in must_run:
        outcomes = found.get(case)
        if not outcomes:
            lines.append(f"{case} did not run")
        elif set(outcomes) != {"passed"}:
            lines.append(
                f"{case} did not pass: " + ", ".join(sorted(set(outcomes) - {"passed"}))
            )
    for case in sorted(set(found) - set(must_run)):
        if case.startswith("UNNAMED "):
            lines.append(f"A test has no case id (EE-NN: or test_ee_NN_): {case[8:]}")
        else:
            lines.append(f"{case} ran but is not in the must-run list")
    if not must_run:
        lines.append("The must-run list is empty")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("list")
    parser.add_argument("--junit", nargs="*", default=[])
    parser.add_argument("--playwright", nargs="*", default=[])
    parser.add_argument(
        "--also", help="a list of AR-NN screen cases that are not user stories"
    )
    parser.add_argument("--side", choices=SIDES)
    parser.add_argument("--tests-dir", type=Path, default=HERE.parent)
    arguments = parser.parse_args(argv)
    results, lines = [], []
    for report, read in [(p, junit_results) for p in arguments.junit] + [
        (p, playwright_results) for p in arguments.playwright
    ]:
        if not Path(report).is_file():
            lines.append(f"No report: {report}")
        else:
            results += read(report)
    must_run = listed(arguments.list)
    if arguments.side:
        per_side, unclaimed = split(must_run, claimed(arguments.tests_dir))
        lines += unclaimed
        must_run = per_side[arguments.side]
    removal = []
    if arguments.also and arguments.side != "command":
        removal = listed(arguments.also, EXTRA_ID)
    stories = must_run
    must_run = must_run + removal
    lines += problems(must_run, results)
    for line in lines:
        print(line, file=sys.stderr)
    side = f" for the {arguments.side} side" if arguments.side else ""
    ran = len({case for case, _ in results} & set(must_run))
    kinds = f"{len(stories)} user-story cases"
    if removal:
        kinds += f" and {len(removal)} removal cases"
    print(f"{kinds} listed{side}, {ran} ran")
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
