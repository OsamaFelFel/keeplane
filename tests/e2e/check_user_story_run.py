"""Fail unless every user-story case in the must-run list ran and passed.

Reads the list (one case id per line, `EE-NN`), the pytest JUnit report of the
command side and the Playwright JSON report of the screen side. A listed case
that has no result, or any result that is skipped, failed or flaky, fails. So
does a case that ran but is not listed, so a new test cannot be forgotten.

    python3 tests/e2e/check_user_story_run.py LIST --junit FILE... --playwright FILE...
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ID = re.compile(r"^EE-\d{2,}$")
SCREEN_TITLE = re.compile(r"^(EE-\d{2,})\b")
COMMAND_NAME = re.compile(r"^test_ee_(\d{2,})(?:_|$)")


def listed(path):
    ids = [line.strip() for line in Path(path).read_text().splitlines() if line.strip()]
    for case in ids:
        if not ID.match(case):
            raise ValueError(f"Not a case id: {case}")
    if len(ids) != len(set(ids)):
        raise ValueError("A case is listed twice")
    return ids


def junit_results(path):
    """(case id, outcome) for each pytest test whose name starts test_ee_NN."""
    results = []
    for case in ET.parse(path).iter("testcase"):
        found = COMMAND_NAME.match(case.get("name", ""))
        if not found:
            continue
        outcome = "passed"
        if case.find("skipped") is not None:
            outcome = "skipped"
        elif case.find("failure") is not None or case.find("error") is not None:
            outcome = "failed"
        results.append((f"EE-{found.group(1)}", outcome))
    return results


def playwright_results(path):
    """(case id, outcome) for each Playwright test whose title starts EE-NN."""
    results = []

    def walk(suite):
        for spec in suite.get("specs", []):
            found = SCREEN_TITLE.match(spec.get("title", ""))
            if not found:
                continue
            for test in spec.get("tests", []):
                status = test.get("status")
                outcome = {"expected": "passed", "skipped": "skipped"}.get(
                    status, "failed"
                )
                if outcome == "passed" and not test.get("results"):
                    outcome = "failed"
                results.append((found.group(1), outcome))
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
        lines.append(f"{case} ran but is not in the must-run list")
    if not must_run:
        lines.append("The must-run list is empty")
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("list")
    parser.add_argument("--junit", nargs="*", default=[])
    parser.add_argument("--playwright", nargs="*", default=[])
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
    lines += problems(must_run, results)
    for line in lines:
        print(line, file=sys.stderr)
    print(
        f"{len(must_run)} user-story cases listed, {len({c for c, _ in results})} ran"
    )
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
