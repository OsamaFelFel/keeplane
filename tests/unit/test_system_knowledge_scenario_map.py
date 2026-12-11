"""Every Spec 013 scenario is listed once in tests/e2e/system-knowledge-cases.md.

A proven scenario names backtest cases that exist in the plain-English file and
in the backtest tests (or, for the knowledge server, KNS cases and their
``test_kns_<n>_*`` tests); a scenario another task owns says "Not proven yet:".
"""

import re
from pathlib import Path

import tests.unit.test_knowledge_backtest as backtest_tests
import tests.unit.test_knowledge_serve as serve_tests
import tests.unit.test_knowledge_terms as terms_tests
from tests.unit.test_knowledge_backtest import CASES

TESTS = Path(__file__).resolve().parents[1]
MAP = TESTS / "e2e/system-knowledge-cases.md"
CASE_FILE = TESTS / "unit/knowledge-backtest-cases.md"
SCENARIOS = {
    ("K1", "Build the reviewed knowledge"),
    ("K1", "Conventions come from the repo's own files"),
    ("K1", "Rules are written by people"),
    ("K1", "The team reviews it like any change"),
    ("K1", "The overview is written only by an allowed model"),
    ("K1", "No long summaries and no guessed flows"),
    ("K2", "Build the index from a commit"),
    ("K2", "What the index holds"),
    ("K2", "Wiring outside the code is read"),
    ("K2", "A document older than its code"),
    ("K2", "The index is not committed"),
    ("K2", "Rebuild after the code changes"),
    ("K2", "Languages"),
    ("K3", "A task in a repo with a knowledge base"),
    ("K3", "The model asks before it searches"),
    ("K3", "The questions it can ask"),
    ("K3", "Answers stay short"),
    ("K3", "The index is older than the code"),
    ("K3", "A repo with no knowledge base"),
    ("K4", "Backtest on a large public repo"),
    ("K4", "The requirement is the change's title and description"),
    ("K4", "The pass mark is real cost at the same score"),
    ("K4", "Input is counted by kind"),
    ("K4", "History comes only through the knowledge base"),
    ("K4", "The run without the knowledge base is kept"),
    ("K4", "Which parts were used"),
    ("K4", "The cost is known before it is spent"),
    ("K5", "The standard layout"),
    ("K6", "Code is the first source"),
    ("K6", "Other sources are named, not built"),
}
CASE_ID = re.compile(r"\b(?:KBT|KNS)-\d+[a-z]?\b")
CATALOGS = {
    "KBT": TESTS / "unit/knowledge-backtest-cases.md",
    "KNS": TESTS / "unit/knowledge-serve-cases.md",
}
SERVE_PROVEN = {
    "The model asks before it searches",
    "The questions it can ask",
    "Answers stay short",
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
            if prefix == "KNS":
                stem = f"test_kns_{case.rsplit('-', 1)[1]}_"
                assert any(
                    n.startswith(stem) for n in dir(serve_tests) + dir(terms_tests)
                ), (name, case)
            if prefix == "KBT":
                assert CASES.get(case), (name, case)
                for test in CASES[case]:
                    owner, method = test.split(".")
                    assert hasattr(getattr(backtest_tests, owner), method), test


def prefix_problems(found):
    """What is wrong with ``(story, name, proof)`` rows: a K4 row must cite only
    KBT cases, a SERVE_PROVEN row only KNS cases, and every other row none."""
    problems = []
    for story, name, proof in found:
        ids = CASE_ID.findall(proof)
        if story == "K4":
            wanted = "KBT"
        elif name in SERVE_PROVEN:
            wanted = "KNS"
        else:
            wanted = None
            if not proof.startswith("Not proven yet:"):
                problems.append((name, "needs Not proven yet:"))
        if wanted is None and ids:
            problems.append((name, "cites a case"))
        if wanted and not ids:
            problems.append((name, "cites no case"))
        if wanted and any(not i.startswith(wanted + "-") for i in ids):
            problems.append((name, f"cites a case that is not {wanted}"))
    return problems


def test_every_k4_scenario_is_proven_here_and_the_rest_wait_for_their_tasks():
    assert prefix_problems(rows()) == []


def test_a_k4_row_citing_a_serve_case_or_the_ask_first_row_citing_a_backtest_case_fails():
    ask = "The model asks before it searches"
    assert prefix_problems([("K4", "x", "KNS-20")])
    assert prefix_problems([("K4", "x", "KBT-01, KNS-20")])
    assert prefix_problems([("K3", ask, "KBT-01")])
    assert prefix_problems([("K3", ask, "KNS-20, KBT-01")])
    assert prefix_problems([("K3", "other", "KNS-20")])
    assert prefix_problems([("K4", "x", "")])
    assert prefix_problems([("K3", "other", "something")])
    assert not prefix_problems([("K4", "x", "KBT-01, KBT-02")])
    assert not prefix_problems([("K3", ask, "KNS-20")])
    assert not prefix_problems(
        [("K3", "other", "Not proven yet: it is a later task here.")]
    )


def test_every_backtest_case_is_named_by_a_scenario_or_a_test():
    catalog = CASE_FILE.read_text()
    ids = set(re.findall(r"^\| (KBT-\d+) ", catalog, re.MULTILINE))
    assert ids == set(CASES)
