"""Every Spec 013 scenario is listed once in tests/e2e/system-knowledge-cases.md.

A proven scenario names backtest cases that exist in the plain-English file and
in the backtest tests; a scenario another task owns says "Not proven yet:".
"""

import re
from pathlib import Path

import tests.unit.test_knowledge_backtest as backtest_tests
from tests.unit.test_knowledge_backtest import CASES

TESTS = Path(__file__).resolve().parents[1]
MAP = TESTS / "e2e/system-knowledge-cases.md"
CASE_FILE = TESTS / "unit/knowledge-backtest-cases.md"
SCENARIOS = {
    ("K1", "Build the knowledge base for a repo"),
    ("K1", "The team reviews it like any change"),
    ("K1", "Rebuild after the code changes"),
    ("K1", "Summaries are written only by an allowed model"),
    ("K2", "The standard layout"),
    ("K3", "A task in a repo with a knowledge base"),
    ("K3", "Detail is loaded only when asked for"),
    ("K3", "A repo with no knowledge base"),
    ("K4", "Backtest against past changes"),
    ("K4", "With and without the knowledge base"),
    ("K4", "The knowledge base does not help"),
    ("K5", "Code is the first source"),
    ("K5", "Other sources are named, not built"),
}
CASE_ID = re.compile(r"\b(?:KBT|KB|KNS)-\d+[a-z]?\b")
CATALOGS = {
    "KBT": TESTS / "unit/knowledge-backtest-cases.md",
    "KB": TESTS / "unit/knowledge-build-cases.md",
    "KNS": TESTS / "unit/knowledge-serve-cases.md",
}


def rows():
    text = MAP.read_text().split("## Spec 013 scenarios", 1)[1]
    found = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and re.fullmatch(r"K\d", cells[0]):
            found.append(tuple(cells))
    return found


def test_every_scenario_is_listed_exactly_once():
    listed = [(story, name) for story, name, _ in rows()]
    assert sorted(listed) == sorted(SCENARIOS)


def test_a_scenario_is_proven_by_cases_or_says_not_proven_yet():
    for story, name, proof in rows():
        if proof.startswith("Not proven yet:"):
            assert len(proof.split()) > 6, name
            assert not CASE_ID.search(proof), name
        else:
            assert CASE_ID.findall(proof), name


def test_every_named_case_is_in_its_own_catalog_and_has_tests():
    for _, name, proof in rows():
        for case in CASE_ID.findall(proof):
            prefix = case.rsplit("-", 1)[0]
            catalog = CATALOGS[prefix].read_text()
            assert re.search(rf"^\| {re.escape(case)}\b", catalog, re.MULTILINE), (
                name,
                case,
            )
            if prefix == "KBT":
                assert CASES.get(case), (name, case)
                for test in CASES[case]:
                    owner, method = test.split(".")
                    assert hasattr(getattr(backtest_tests, owner), method), test


def test_k4_is_proven_here():
    proven = {
        name for story, name, proof in rows() if story == "K4" and CASE_ID.search(proof)
    }
    assert len(proven) == 3
