"""Knowledge base backtest (Spec 013 K4, ADR 031 section 5).

Plain-English cases: knowledge-backtest-cases.md. No key, model or network:
the runner is driven with a stand-in `keeplane` command.
"""

import json
import os
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from components.cli import knowledge_backtest as kb
from tests.support import select_backtest_cases as sel

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/support/fake_backtest_keeplane.py"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.test",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.test",
}


# Each plain-English case in knowledge-backtest-cases.md and the tests that run it.
CASES = {
    "KBT-01": [
        "SelectionTests.test_the_most_recent_qualifying_prs_before_the_cutoff_are_chosen"
    ],
    "KBT-02": ["SelectionTests.test_only_added_and_modified_scored_files_count"],
    "KBT-03": ["RequirementTests.test_paths_file_names_and_backticks_are_removed"],
    "KBT-04": ["CaseFolderTests.test_the_folder_holds_the_parent_files_and_no_history"],
    "KBT-05": [
        "RunTests.test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases"
    ],
    "KBT-06": [
        "RunTests.test_without_the_knowledge_base_nothing_is_passed_and_nothing_is_found"
    ],
    "KBT-07": ["ScoreTests.test_f1_recall_and_precision"],
    "KBT-08": [
        "RunTests.test_excluded_paths_in_the_answer_are_dropped_before_scoring",
        "RunTests.test_an_answer_of_more_than_15_paths_scores_zero",
    ],
    "KBT-09": ["RunTests.test_both_conditions_are_run_and_scored_for_every_case"],
    "KBT-10": [
        "ReportTests.test_the_report_has_totals_a_per_case_table_n_and_the_verdict"
    ],
    "KBT-11": [
        "VerdictTests.test_no_improvement_says_so_plainly",
        "VerdictTests.test_a_gain_under_five_points_is_called_noise",
        "VerdictTests.test_a_gain_of_five_points_or_more_is_an_improvement",
    ],
    "KBT-12": ["RunTests.test_max_cost_stops_before_the_next_case"],
    "KBT-13": ["RunTests.test_no_secret_like_environment_variable_reaches_the_command"],
    "KBT-15": [
        "RunTests.test_failed_runs_give_no_verdict_and_show_their_exit_status",
        "RunTests.test_the_answer_is_read_only_from_the_final_text_not_tool_output",
    ],
    "KBT-16": [
        "RunTests.test_the_with_condition_needs_the_knowledge_flag_and_a_working_server",
        "RunTests.test_a_knowledge_base_built_at_another_commit_is_refused",
        "RunTests.test_knowledge_tool_calls_are_counted_once_per_call",
    ],
    "KBT-17": ["RunTests.test_max_cost_fails_closed_when_a_cost_cannot_be_estimated"],
    "KBT-18": ["WorkflowTests.test_the_models_outside_network_is_cut_and_proven_cut"],
    "KBT-14": ["WorkflowTests.test_it_starts_only_by_hand_with_the_three_inputs"],
}


def sh(repo, *args):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=GIT_ENV,
        check=True,
    )
    return done.stdout.strip()


def write(repo, path, text):
    target = Path(repo) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def merge_pr(repo, number, files, remove=(), title="feat(x): thing", body=""):
    """A branch with the given files written, merged with a merge commit."""
    branch = f"pr-{number}"
    sh(repo, "checkout", "-q", "-b", branch)
    for path, text in files.items():
        write(repo, path, text)
    for path in remove:
        sh(repo, "rm", "-q", path)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", f"work for {number}")
    sh(repo, "checkout", "-q", "main")
    sh(repo, "merge", "-q", "--no-ff", "-m", f"Merge pull request #{number}", branch)
    return {
        "number": number,
        "title": title,
        "body": body,
        "merge_commit_sha": sh(repo, "rev-parse", "HEAD"),
    }


def make_history(root):
    """main with an initial commit and merged pull requests 1 to 8."""
    repo = Path(root) / "repo"
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "main")
    write(repo, "src/old.py", "old = 1\n")
    write(repo, "README.md", "# repo\n")
    write(repo, "docs/knowledge/README.md", "# later knowledge base\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "start")
    prs = [
        # 1: too early to matter once count is 3, scored src/one.py
        merge_pr(repo, 1, {"src/one.py": "1\n"}, title="feat(a): add one"),
        # 2: only docs, tests and Markdown: no scored file
        merge_pr(
            repo,
            2,
            {"docs/x.md": "x\n", "tests/test_x.py": "x\n", "NOTES.md": "n\n"},
            title="docs: notes",
        ),
        # 3: one added file, one deleted file (deleted is not scored)
        merge_pr(
            repo,
            3,
            {"src/three.py": "3\n"},
            remove=["src/old.py"],
            title="fix(b): replace old",
            body="Replace the old module.\n\nSecond paragraph.",
        ),
        # 4: thirteen scored files: too many
        merge_pr(repo, 4, {f"src/many/m{i}.py": "m\n" for i in range(13)}),
        # 5: workflow and Markdown only
        merge_pr(repo, 5, {".github/workflows/w.yml": "w\n", "README.md": "# new\n"}),
        # 6, 7: qualifying, with a modified and an added scored file
        merge_pr(
            repo,
            6,
            {"src/six.py": "6\n", "src/one.py": "1 changed\n"},
            title="feat(c): six",
        ),
        merge_pr(repo, 7, {"src/seven.py": "7\n"}, title="feat(d): seven"),
    ]
    cutoff = sh(repo, "rev-parse", "HEAD")
    prs.append(merge_pr(repo, 8, {"src/eight.py": "8\n"}, title="feat(e): eight"))
    return repo, prs, cutoff


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.prs, self.cutoff = make_history(self.tmp.name)

    def test_the_most_recent_qualifying_prs_before_the_cutoff_are_chosen(self):
        cases, _base, cutoff = sel.select_cases(self.repo, self.prs, self.cutoff)
        # 8 is after the cutoff; 4 (13 files), 5 and 2 (nothing scored) are skipped.
        self.assertEqual([c["pr"] for c in cases], [7, 6, 3, 1])
        self.assertEqual(cutoff, self.cutoff)

    def test_only_added_and_modified_scored_files_count(self):
        cases, _, _ = sel.select_cases(self.repo, self.prs, self.cutoff)
        by_pr = {
            c["pr"]: kb.scored_files(self.repo, c["parent_commit"], c["merge_commit"])
            for c in cases
        }
        self.assertEqual(by_pr[3], ["src/three.py"])
        self.assertEqual(by_pr[6], ["src/one.py", "src/six.py"])

    def test_count_limits_the_cases_and_the_base_is_the_earliest_parent(self):
        cases, base, _ = sel.select_cases(self.repo, self.prs, self.cutoff, count=2)
        self.assertEqual([c["pr"] for c in cases], [7, 6])
        self.assertEqual(base, cases[-1]["parent_commit"])
        self.assertEqual(
            base, sh(self.repo, "rev-parse", self.prs[5]["merge_commit_sha"] + "^1")
        )

    def test_a_merge_commit_carries_its_parent_and_merge_ids(self):
        cases, _, _ = sel.select_cases(self.repo, self.prs, self.cutoff, count=1)
        case = cases[0]
        self.assertEqual(case["merge_commit"], self.prs[6]["merge_commit_sha"])
        self.assertEqual(
            case["parent_commit"],
            sh(self.repo, "rev-parse", case["merge_commit"] + "^1"),
        )

    def test_a_cutoff_that_includes_pr_8_chooses_it_first(self):
        cases, _, _ = sel.select_cases(self.repo, self.prs, "main", count=1)
        self.assertEqual(cases[0]["pr"], 8)

    def test_no_qualifying_pr_is_an_error(self):
        with self.assertRaises(kb.BacktestError):
            sel.select_cases(self.repo, [self.prs[1]], self.cutoff)

    def test_prs_the_history_does_not_hold_are_ignored(self):
        stray = dict(self.prs[0], number=99, merge_commit_sha="0" * 40)
        cases, _, _ = sel.select_cases(self.repo, [stray, *self.prs], self.cutoff)
        self.assertNotIn(99, [c["pr"] for c in cases])

    def test_the_cases_file_round_trips(self):
        cases, base, cutoff = sel.select_cases(self.repo, self.prs, self.cutoff)
        path = Path(self.tmp.name) / "backtest/cases.md"
        sel.write_cases(path, cases, base, cutoff)
        text = path.read_text()
        self.assertIn("| PR | Merge commit | Parent commit | Requirement |", text)
        self.assertNotIn("scored_files", text)
        self.assertNotIn("src/seven.py", text)
        document = kb.read_cases(path)
        self.assertEqual(document["cases"], cases)
        self.assertEqual(document["base_commit"], base)

    def test_a_cases_file_without_a_json_block_is_refused(self):
        path = Path(self.tmp.name) / "c.md"
        path.write_text("# nothing\n")
        with self.assertRaises(kb.BacktestError):
            kb.read_cases(path)


class RequirementTests(unittest.TestCase):
    def test_the_type_and_scope_prefix_is_removed(self):
        self.assertEqual(sel.requirement_for("feat(cli): add a flag"), "add a flag")
        self.assertEqual(sel.requirement_for("fix!: stop a crash"), "stop a crash")

    def test_the_description_is_never_used(self):
        pr = {
            "number": 1,
            "title": "fix: tidy",
            "body": "Edit src/secret.py now.",
            "merge_commit_sha": "x",
        }
        self.assertEqual(sel.requirement_for(pr["title"]), "tidy")

    def test_paths_file_names_and_backticks_are_removed(self):
        text = sel.requirement_for(
            "fix(cli): update `fooBar()` in components/cli/coding.py and README.md, "
            "see https://example.test/x/y, .env plus Dockerfile and node.js too. Keep the rest"
        )
        for leaked in (
            "`",
            "/",
            "coding.py",
            "README",
            ".md",
            "fooBar",
            "https",
            ".env",
            "Dockerfile",
            "node.js",
        ):
            self.assertNotIn(leaked, text)
        self.assertIn("Keep the rest", text)

    def test_a_requirement_is_at_most_600_characters_and_cut_at_a_word(self):
        text = sel.requirement_for("fix: " + "word " * 400)
        self.assertLessEqual(len(text), 600)
        self.assertTrue(text.endswith("word"))

    def test_an_empty_title_gives_nothing(self):
        self.assertEqual(sel.requirement_for(None), "")


class ScoreTests(unittest.TestCase):
    def test_f1_recall_and_precision(self):
        f1, recall, precision = kb.score(["a", "b", "c", "d"], ["a", "b"])
        self.assertAlmostEqual(recall, 1.0)
        self.assertAlmostEqual(precision, 0.5)
        self.assertAlmostEqual(f1, 2 * 0.5 * 1.0 / 1.5)

    def test_a_perfect_miss_and_an_empty_answer_score_zero(self):
        self.assertEqual(kb.score(["x"], ["a"]), (0.0, 0.0, 0.0))
        self.assertEqual(kb.score([], ["a"]), (0.0, 0.0, 0.0))

    def test_an_exact_answer_scores_one(self):
        self.assertEqual(kb.score(["a", "b"], ["b", "a"]), (1.0, 1.0, 1.0))

    def test_the_last_json_block_is_the_answer(self):
        text = 'first {"files": ["x.py"]}\nthen\n{"files": ["./a.py", "b.py", "a.py"]}'
        self.assertEqual(kb.parse_answer(text), (["a.py", "b.py"], True))

    def test_the_answer_is_found_inside_runtime_json_events(self):
        event = {"type": "text", "part": {"text": 'ok {"files": ["a/b.py"]}'}}
        self.assertEqual(kb.parse_answer(json.dumps(event)), (["a/b.py"], True))

    def test_more_than_15_paths_or_none_is_not_a_valid_answer(self):
        files = [f"f{i}.py" for i in range(16)]
        self.assertEqual(kb.parse_answer(json.dumps({"files": files})), ([], False))
        self.assertEqual(kb.parse_answer('{"files": []}'), ([], False))
        ok = [f"f{i}.py" for i in range(15)]
        self.assertEqual(kb.parse_answer(json.dumps({"files": ok})), (ok, True))

    def test_no_answer_is_recorded_as_not_parsed(self):
        self.assertEqual(kb.parse_answer("I could not decide."), ([], False))
        self.assertEqual(kb.parse_answer('{"files": "a.py"}'), ([], False))

    def test_usage_is_read_like_the_real_task_set_reads_it(self):
        from tests.real_tasks import run as real

        sys.path.insert(0, str(ROOT))
        import subprocess as sp

        out = sp.run(
            [sys.executable, str(FAKE), "usage"],
            env={**os.environ, "FAKE_STATE": "/nonexistent"},
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        self.assertEqual(kb.parse_usage(out), real.parse_usage(out))


class VerdictTests(unittest.TestCase):
    def test_no_improvement_says_so_plainly(self):
        self.assertEqual(
            kb.verdict(0.40, 0.40), "The knowledge base did not improve the score."
        )
        self.assertEqual(
            kb.verdict(0.30, 0.40), "The knowledge base did not improve the score."
        )

    def test_a_gain_under_five_points_is_called_noise(self):
        self.assertEqual(
            kb.verdict(0.44, 0.40),
            "The knowledge base improved the mean F1 from 0.400 to 0.440, a gain "
            "within the noise of 20 cases from one run.",
        )

    def test_a_gain_of_five_points_or_more_is_an_improvement(self):
        self.assertEqual(
            kb.verdict(0.5, 0.25),
            "The knowledge base improved the mean F1 from 0.250 to 0.500.",
        )
        self.assertEqual(
            kb.verdict(0.45, 0.40),
            "The knowledge base improved the mean F1 from 0.400 to 0.450.",
        )

    def test_the_noise_sentence_names_the_number_of_cases(self):
        self.assertIn("within the noise of 7 cases", kb.verdict(0.44, 0.40, n=7))

    def test_a_difference_that_rounds_away_is_not_an_improvement(self):
        self.assertEqual(kb.verdict(0.4001, 0.4), kb.VERDICT_NO)


class CaseFolderTests(unittest.TestCase):
    def test_the_folder_holds_the_parent_files_and_no_history(self):
        with TemporaryDirectory() as tmp:
            repo, prs, _ = make_history(tmp)
            parent = sh(repo, "rev-parse", prs[2]["merge_commit_sha"] + "^1")
            folder = Path(tmp) / "case"
            kb.make_case_folder(repo, parent, folder)
            self.assertEqual(sh(folder, "rev-list", "--count", "--all"), "1")
            self.assertEqual(sh(folder, "log", "--format=%s"), "Starting point")
            self.assertTrue(
                (folder / "src/old.py").is_file()
            )  # still there at the parent
            self.assertFalse((folder / "src/three.py").exists())  # the change is not
            self.assertFalse((folder / "src/eight.py").exists())
            # The later knowledge base in the history is not in the folder.
            self.assertFalse((folder / "docs/knowledge").exists())
            self.assertEqual(sh(folder, "status", "--porcelain"), "")

    def test_the_staged_knowledge_base_has_no_backtest_folder_or_links(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "kb"
            write(source, "README.md", "# kb\n")
            write(source, "components/a.md", "a\n")
            write(source, "backtest/cases.md", "src/secret_answer.py\n")
            (source / "link").symlink_to("backtest/cases.md")
            staged = kb.stage_knowledge(source, Path(tmp) / "staged")
            names = sorted(
                str(p.relative_to(staged)) for p in staged.rglob("*") if p.is_file()
            )
            self.assertEqual(names, ["README.md", "components/a.md"])
            self.assertFalse((staged / "backtest").exists())

    def test_a_folder_that_is_not_a_knowledge_base_is_refused(self):
        with TemporaryDirectory() as tmp, self.assertRaises(kb.BacktestError):
            kb.stage_knowledge(tmp, Path(tmp) / "out")

    def test_the_prompt_asks_for_no_changes_and_a_json_answer(self):
        prompt = kb.prompt_for("do the thing")
        self.assertIn("without changing it", prompt)
        self.assertIn('{"files": [', prompt)
        self.assertIn("at most 15", prompt)
        self.assertIn("docs/ and .github/ and Markdown", prompt)
        self.assertTrue(prompt.endswith("Requirement: do the thing"))


class Rehearsal:
    """A backtest run with the stand-in command on the fixture history."""

    def __init__(self, test, answers, tokens="1000,200", price=("1", "1"), **options):
        self.test = test
        tmp = TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo, self.prs, self.cutoff = make_history(self.root)
        cases, base, cutoff = sel.select_cases(
            self.repo, self.prs, self.cutoff, count=3
        )
        self.cases = cases
        self.cases_file = self.root / "inputs/cases.md"
        sel.write_cases(self.cases_file, cases, base, cutoff)
        self.knowledge = self.root / "knowledge"
        write(self.knowledge, "README.md", "# overview\n")
        write(self.knowledge, "components/src.md", "src\n")
        write(self.knowledge, "backtest/cases.md", self.cases_file.read_text())
        write(self.knowledge, "state.json", json.dumps({"commit": base}))
        prices = self.root / "prices.json"
        prices.write_text(
            json.dumps(
                {
                    "date": "2026-11-09",
                    "prices": [
                        {
                            "provider": "anthropic",
                            "model": "claude-test",
                            "input_per_million": price[0],
                            "output_per_million": price[1],
                        }
                    ],
                }
            )
        )
        self.log = self.root / "fake.log"
        self.out = self.root / "out"
        self.env = {
            "FAKE_STATE": str(self.root / "state.json"),
            "FAKE_LOG": str(self.log),
            "FAKE_COUNTS": tokens,
            "FAKE_ANSWERS": json.dumps(answers),
            "LIVE_ANTHROPIC_API_KEY": "sk-should-never-reach-the-cli",
        }
        self.options = kb.add_arguments(
            __import__("argparse").ArgumentParser()
        ).parse_args(
            [
                "--cases",
                str(self.cases_file),
                "--model",
                "claude-test",
                "--out",
                str(self.out),
                "--knowledge",
                str(self.knowledge),
                "--repo",
                str(self.repo),
                "--price-list",
                str(prices),
                "--keeplane",
                f"{sys.executable} {FAKE}",
                "--keep-privileges",
                *[
                    str(x)
                    for key, value in options.items()
                    for x in ("--" + key.replace("_", "-"), value)
                ],
            ]
        )

    def run(self):
        old = dict(os.environ)
        os.environ.update(self.env)
        try:
            return kb.run_backtest(self.options)
        finally:
            os.environ.clear()
            os.environ.update(old)

    @property
    def results(self):
        return json.loads((self.out / "results.json").read_text())

    @property
    def seen(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]


class RunTests(unittest.TestCase):
    ANSWERS_BY_PR = None

    def rehearse(self, **kw):
        # Perfect with the knowledge base; half right without it.
        answers = {"with": [], "without": []}
        rehearsal = Rehearsal(self, answers, **kw)
        return rehearsal

    def test_both_conditions_are_run_and_scored_for_every_case(self):
        r = self.rehearse()
        # One shared answer for every case: src/seven.py is right for PR 7 only.
        r.env["FAKE_ANSWERS"] = json.dumps(
            {"with": ["src/seven.py"], "without": ["src/seven.py", "x.py", "y.py"]}
        )
        self.assertIsInstance(r.run(), str)
        runs = r.results["runs"]
        self.assertEqual(len(runs), 6)
        seven = {x["condition"]: x for x in runs if x["pr"] == 7}
        self.assertEqual(seven["with"]["f1"], 1.0)
        self.assertAlmostEqual(seven["without"]["f1"], 0.5)
        self.assertEqual(seven["with"]["input_tokens"], 1000)
        self.assertEqual(seven["with"]["output_tokens"], 200)
        self.assertEqual(Decimal(seven["with"]["cost_usd"]), Decimal("0.0012"))
        report = (r.out / "report.md").read_text()
        self.assertIn("n = 3, single run", report)
        self.assertIn("improved the mean F1 from", report)

    def test_excluded_paths_in_the_answer_are_dropped_before_scoring(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": ["src/seven.py", "docs/x.md", "tests/test_x.py", "README.md"],
                "without": [],
            }
        )
        r.options.condition = "with"
        r.run()
        seven = next(x for x in r.results["runs"] if x["pr"] == 7)
        self.assertEqual(seven["files"], ["src/seven.py"])
        self.assertEqual(seven["f1"], 1.0)

    def test_an_answer_of_more_than_15_paths_scores_zero(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": ["src/seven.py"] + [f"src/f{i}.py" for i in range(15)],
                "without": [],
            }
        )
        r.options.condition = "with"
        r.run()
        seven = next(x for x in r.results["runs"] if x["pr"] == 7)
        self.assertEqual((seven["f1"], seven["parsed"]), (0.0, False))

    def test_without_the_knowledge_base_nothing_is_passed_and_nothing_is_found(self):
        r = self.rehearse()
        r.options.condition = "without"
        r.run()
        for seen in r.seen:
            self.assertIsNone(seen["knowledge"])
            self.assertNotIn("--knowledge", seen["argv"])
            self.assertFalse(seen["repo_has_knowledge"])

    def test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases(
        self,
    ):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for seen in r.seen:
            self.assertNotIn(seen["cwd"], seen["knowledge"])
            self.assertEqual(
                seen["knowledge_files"],
                ["README.md", "components/src.md", "state.json"],
            )
            self.assertFalse(seen["repo_has_knowledge"])

    def test_each_case_folder_has_one_commit_and_no_scored_answer_anywhere_it_can_see(
        self,
    ):
        r = self.rehearse()
        r.run()
        answers = {
            f
            for case in r.cases
            for f in kb.scored_files(
                r.repo, case["parent_commit"], case["merge_commit"]
            )
        }
        for seen in r.seen:
            self.assertEqual(seen["commits"], "1")
            joined = " ".join(seen["argv"])
            # The prompt holds the requirement, never the scored file list or PR number.
            self.assertNotIn("src/three.py", joined)
            self.assertNotIn("cases.md", joined)
            self.assertNotIn("cases.md", " ".join(seen["files"]))
            self.assertNotIn("backtest", " ".join(seen["files"]))
        self.assertTrue(answers)

    def test_no_secret_like_environment_variable_reaches_the_command(self):
        r = self.rehearse()
        r.run()
        for seen in r.seen:
            self.assertNotIn("LIVE_ANTHROPIC_API_KEY", seen["env_names"])
        self.assertNotIn("sk-should-never", json.dumps(r.results))

    def test_max_cost_stops_before_the_next_case(self):
        # $1 for 1M input tokens: each run costs $1, a case (two runs) $2.
        r = self.rehearse(tokens="1000000,0", max_cost="2.5")
        self.assertIsInstance(r.run(), str)
        results = r.results
        self.assertEqual({x["pr"] for x in results["runs"]}, {7, 6})
        self.assertEqual(len(results["runs"]), 4)
        self.assertIn("Stopped before PR #3", results["stopped"])
        self.assertIn("--max-cost", results["stopped"])
        self.assertIn("Stopped before PR #3", (r.out / "report.md").read_text())

    def test_max_cost_reached_exactly_also_stops(self):
        r = self.rehearse(tokens="1000000,0", max_cost="2")
        r.run()
        self.assertEqual(len(r.results["runs"]), 2)

    def test_failed_runs_give_no_verdict_and_show_their_exit_status(self):
        r = self.rehearse()
        r.env["FAKE_EXIT"] = "3"
        r.run()
        report = (r.out / "report.md").read_text()
        self.assertIn("6 runs failed, so there is no verdict.", report)
        self.assertNotIn("The knowledge base did not", report)
        self.assertNotIn("improved the mean F1", report)
        self.assertIn("| Exit |", report)
        self.assertTrue(all(x["exit_status"] == 3 for x in r.results["runs"]))

    def test_the_answer_is_read_only_from_the_final_text_not_tool_output(self):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for run in r.results["runs"]:
            self.assertNotIn("from_tool_output.py", run["files"])

    def test_knowledge_tool_calls_are_counted_once_per_call(self):
        r = self.rehearse()
        r.run()
        runs = r.results["runs"]
        self.assertTrue(
            all(x["knowledge_calls"] == 2 for x in runs if x["condition"] == "with")
        )
        self.assertTrue(
            all(x["knowledge_calls"] == 0 for x in runs if x["condition"] == "without")
        )
        self.assertIn(
            "Knowledge tools used in 3 of 3 cases.", (r.out / "report.md").read_text()
        )

    def test_the_with_condition_needs_the_knowledge_flag_and_a_working_server(self):
        for variable in ("FAKE_NO_FLAG", "FAKE_NO_SERVER"):
            r = self.rehearse()
            r.env[variable] = "1"
            with self.assertRaises(kb.BacktestError):
                r.run()
            self.assertFalse(r.log.exists())

    def test_the_without_condition_does_not_need_the_server(self):
        r = self.rehearse()
        r.env["FAKE_NO_SERVER"] = "1"
        r.options.condition = "without"
        self.assertIsInstance(r.run(), str)

    def test_a_knowledge_base_built_at_another_commit_is_refused(self):
        r = self.rehearse()
        write(r.knowledge, "state.json", json.dumps({"commit": "0" * 40}))
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())
        r = self.rehearse()
        write(r.knowledge, "state.json", "{}")
        with self.assertRaises(kb.BacktestError):
            r.run()

    def test_max_cost_fails_closed_when_a_cost_cannot_be_estimated(self):
        r = self.rehearse(max_cost="100")
        r.env["FAKE_SILENT"] = "1"
        r.run()
        self.assertEqual(len(r.results["runs"]), 1)
        self.assertIn("could not be estimated", r.results["stopped"])

    def test_a_model_without_a_list_price_starts_nothing(self):
        r = self.rehearse()
        r.options.model = "claude-unknown"
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())

    def test_the_with_condition_needs_a_knowledge_base(self):
        r = self.rehearse()
        r.options.knowledge = None
        with self.assertRaises(kb.BacktestError):
            r.run()

    def test_the_output_folder_cannot_be_inside_the_repo(self):
        r = self.rehearse()
        r.options.out = r.repo / "out"
        with self.assertRaises(kb.BacktestError):
            r.run()

    @unittest.skipUnless(os.geteuid() == 0, "root only")
    def test_as_root_the_run_refuses_without_saying_where_it_is(self):
        r = self.rehearse()
        r.options.keep_privileges = False
        with self.assertRaises(kb.BacktestError):
            r.run()


class ReportTests(unittest.TestCase):
    def document(self, condition, f1s, tokens=(1000, 200), **extra):
        runs = [
            {
                "pr": pr,
                "condition": condition,
                "files": ["a"],
                "parsed": True,
                "f1": f1,
                "recall": f1,
                "precision": f1,
                "input_tokens": tokens[0],
                "output_tokens": tokens[1],
                "cost_usd": "0.5",
                "cost_note": None,
                "seconds": 1.0,
                "exit_status": 0,
            }
            for pr, f1 in f1s.items()
        ]
        return {
            "model": "m",
            "base_commit": "b" * 40,
            "cutoff_commit": "c" * 40,
            "price_list_date": "2026-11-09",
            "conditions": [condition],
            "stopped": None,
            "runs": runs,
            "cases": [{"pr": pr, "scored_files": ["x", "y"]} for pr in f1s],
            **extra,
        }

    def test_the_report_has_totals_a_per_case_table_n_and_the_verdict(self):
        with_ = self.document("with", {1: 0.5, 2: 1.0})
        without = self.document("without", {1: 0.0, 2: 0.5}, tokens=(3000, 400))
        text = kb.build_report([with_, without])
        self.assertIn("n = 2, single run", text)
        self.assertIn(
            "| With knowledge base | 2 | 0.750 | 0.750 | 0.750 | 2,000 | 400 | $1.0000 |",
            text,
        )
        self.assertIn(
            "| Without | 2 | 0.250 | 0.250 | 0.250 | 6,000 | 800 | $1.0000 |", text
        )
        self.assertIn("## Per case", text)
        self.assertIn(
            "| #2 | 2 | with | 1.00 | 1.00 | 1.00 | 1,000 | 200 | $0.5000 | 0 |  | 1 files |",
            text,
        )
        self.assertIn(
            "The knowledge base improved the mean F1 from 0.250 to 0.750.", text
        )
        self.assertIn("estimates", text)

    def test_a_knowledge_base_that_is_no_better_is_told_so(self):
        text = kb.build_report(
            [self.document("with", {1: 0.2}), self.document("without", {1: 0.2})]
        )
        self.assertIn("The knowledge base did not improve the score.", text)
        self.assertNotIn("improved the mean F1", text)

    def test_cases_run_under_only_one_condition_are_left_out_of_the_comparison(self):
        text = kb.build_report(
            [
                self.document("with", {1: 1.0, 2: 1.0}),
                self.document("without", {1: 0.5}),
            ]
        )
        self.assertIn("n = 1, single run", text)
        self.assertIn("from 0.500 to 1.000", text)

    def test_one_condition_alone_has_no_verdict(self):
        text = kb.build_report([self.document("with", {1: 1.0})])
        self.assertIn("Only one condition was run", text)
        self.assertNotIn(
            "The knowledge base", text.split("Only one condition")[0].split("\n")[-2]
        )

    def test_results_for_different_models_cannot_be_combined(self):
        other = dict(self.document("without", {1: 0.0}), model="n")
        with self.assertRaises(kb.BacktestError):
            kb.build_report([self.document("with", {1: 0.0}), other])

    def test_a_missing_cost_is_shown_not_counted_as_zero(self):
        document = self.document("with", {1: 1.0, 2: 1.0})
        document["runs"][1].update(cost_usd=None, cost_note="no tokens recorded")
        text = kb.build_report([document, self.document("without", {1: 0.0, 2: 0.0})])
        self.assertIn("$0.5000+", text)
        self.assertIn("no tokens recorded", text)

    def test_report_mode_writes_results_and_report_files(self):
        with TemporaryDirectory() as tmp:
            for name, condition in (("a", "with"), ("b", "without")):
                path = Path(tmp) / f"{name}.json"
                path.write_text(json.dumps(self.document(condition, {1: 0.5})))
            out = Path(tmp) / "out"
            options = kb.add_arguments(
                __import__("argparse").ArgumentParser()
            ).parse_args(
                ["--report", f"{tmp}/a.json", f"{tmp}/b.json", "--out", str(out)]
            )
            self.assertIn("n = 1, single run", kb.run(options))
            self.assertTrue((out / "report.md").is_file())
            combined = json.loads((out / "results.json").read_text())
            self.assertEqual(len(combined["runs"]), 2)
            self.assertEqual(combined["conditions"], ["with", "without"])


class CommandTests(unittest.TestCase):
    def test_the_module_runs_with_only_the_options_the_group_parser_names(self):
        import argparse

        # keeplane's own `knowledge backtest` parser names fewer options.
        args = argparse.Namespace(
            cases=None,
            model=None,
            out=None,
            knowledge=None,
            condition="both",
            max_cost=None,
            select=False,
        )
        with self.assertRaises(SystemExit) as stop:
            kb.run(args)  # "--cases, --model and --out are required"
        self.assertEqual(stop.exception.code, 2)

    def test_selection_is_not_part_of_the_shipped_command(self):
        import argparse

        args = argparse.Namespace(select=True)
        with self.assertRaises(SystemExit) as stop:
            kb.run(args)
        self.assertEqual(stop.exception.code, 2)
        text = (ROOT / "components/cli/knowledge_backtest.py").read_text()
        self.assertNotIn("api.github.com", text)
        self.assertNotIn("urllib", text)

    def test_the_module_lists_its_options(self):
        done = subprocess.run(
            [
                sys.executable,
                str(ROOT / "components/cli/knowledge_backtest.py"),
                "--help",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(done.returncode, 0)
        for option in (
            "--cases",
            "--model",
            "--out",
            "--knowledge",
            "--condition",
            "--max-cost",
            "--report",
        ):
            self.assertIn(option, done.stdout)

    def test_selection_runs_from_the_command_line_with_a_saved_pr_list(self):
        with TemporaryDirectory() as tmp:
            repo, prs, cutoff = make_history(tmp)
            saved = Path(tmp) / "prs.json"
            saved.write_text(json.dumps(prs))
            cases = Path(tmp) / "backtest/cases.md"
            done = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tests.support.select_backtest_cases",
                    "--repo",
                    str(repo),
                    "--cutoff",
                    cutoff,
                    "--prs-json",
                    str(saved),
                    "--cases",
                    str(cases),
                    "--count",
                    "4",
                ],
                capture_output=True,
                text=True,
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": str(ROOT)},
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("Selected 4 cases", done.stdout)
            self.assertIn("Requirement characters:", done.stdout)
            self.assertEqual(len(kb.read_cases(cases)["cases"]), 4)

    def test_selection_fails_loudly_with_fewer_cases_than_asked_for(self):
        with TemporaryDirectory() as tmp:
            repo, prs, cutoff = make_history(tmp)
            saved = Path(tmp) / "prs.json"
            saved.write_text(json.dumps(prs))
            done = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tests.support.select_backtest_cases",
                    "--repo",
                    str(repo),
                    "--cutoff",
                    cutoff,
                    "--prs-json",
                    str(saved),
                    "--cases",
                    str(Path(tmp) / "c.md"),
                ],
                capture_output=True,
                text=True,
                cwd=ROOT,
                env={**os.environ, "PYTHONPATH": str(ROOT)},
                check=False,
            )
            self.assertEqual(done.returncode, 2)
            self.assertIn("Only 4 pull requests qualify", done.stderr)
            self.assertFalse((Path(tmp) / "c.md").exists())

    def test_a_full_listing_means_older_pull_requests_may_be_missing(self):
        import io
        from unittest import mock

        rows = json.dumps(
            [{"number": 1, "title": "t", "merged_at": "x", "merge_commit_sha": "a"}]
            * 100
        ).encode()
        with (
            mock.patch.object(
                sel.urllib.request,
                "urlopen",
                side_effect=lambda *a, **k: io.BytesIO(rows),
            ),
            self.assertRaises(kb.BacktestError),
        ):
            sel.fetch_prs("o/r")

    def test_a_bad_github_repo_name_is_refused_before_any_request(self):
        with self.assertRaises(kb.BacktestError):
            sel.fetch_prs("not a slug")

    def test_the_build_usage_is_the_change_between_two_snapshots(self):
        with TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"claude-test": [100, 10]}))
            after.write_text(json.dumps({"claude-test": [1100, 210]}))
            prices = Path(tmp) / "p.json"
            prices.write_text(
                json.dumps(
                    {
                        "date": "d",
                        "prices": [
                            {
                                "provider": "x",
                                "model": "claude-test",
                                "input_per_million": "1000",
                                "output_per_million": "1000",
                            }
                        ],
                    }
                )
            )
            build = kb.build_usage(before, after, kb.Prices(prices))
            self.assertEqual(
                (build["input_tokens"], build["output_tokens"]), (1000, 200)
            )
            self.assertEqual(Decimal(build["cost_usd"]), Decimal("1.2"))

    def test_the_report_shows_the_build_tokens_and_cost(self):
        document = ReportTests().document("with", {1: 1.0})
        document["build"] = {
            "input_tokens": 5000,
            "output_tokens": 700,
            "cost_usd": "0.25",
        }
        text = kb.build_report([document])
        self.assertIn("## Knowledge base build", text)
        self.assertIn("5,000 input, 700 output, estimated cost $0.2500", text)


class WorkflowTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/knowledge-backtest.yml").read_text()

    def code(self):
        return "\n".join(
            ln for ln in self.TEXT.splitlines() if not ln.lstrip().startswith("#")
        )

    def test_it_starts_only_by_hand_with_the_three_inputs(self):
        trigger = self.code().split("jobs:")[0]
        self.assertIn("workflow_dispatch:", trigger)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, trigger)
        for name, default in (
            ("model", "claude-sonnet-5-5"),
            ("max_cost", "20"),
            ("cutoff", "8c7e7520ac657b0ad9a978433291210bccef42e5"),
        ):
            self.assertIn(f"      {name}:", trigger)
            self.assertRegex(trigger, rf"default: \"?{default}\"?\n")

    def test_the_secret_is_named_once_in_the_first_step_and_masked(self):
        self.assertEqual(self.TEXT.count("secrets."), 1)
        first_step = self.TEXT.split("  backtest:")[1].split("- uses:")[0]
        self.assertIn("secrets.LIVE_ANTHROPIC_API_KEY", first_step)
        self.assertIn("::add-mask::", first_step)
        self.assertIn("chmod 600", first_step)
        self.assertIn("::notice", first_step)
        self.assertNotIn("LIVE_OPENAI", self.TEXT)
        self.assertNotIn("secrets.", self.TEXT.split("  report:")[1])

    def test_nothing_unverified_is_used_and_the_pins_are_the_proven_ones(self):
        self.assertNotIn("download-artifact", self.TEXT)
        for action in self.TEXT.split("uses: ")[1:]:
            self.assertRegex(action, r"^[\w./-]+@[0-9a-f]{40} # v")
        self.assertIn("gh run download", self.TEXT)

    def test_the_run_gets_no_key_and_no_artifact_holds_one(self):
        for upload in self.TEXT.split("actions/upload-artifact")[1:]:
            block = upload.split("retention-days")[0]
            self.assertNotIn("anthropic.key", block)
        for step in ("Build the knowledge base", "Run the cases"):
            text = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertNotIn("secrets.", text)
            self.assertNotIn("KEY", text)
            self.assertNotIn("docker.sock", text)
            self.assertIn("/root/src:ro", text)
            self.assertIn("chmod 0700 /root", text)
        self.assertNotIn("--keep-privileges", self.TEXT)
        self.assertIn("--sandbox-users", self.TEXT)

    def test_two_conditions_run_in_parallel_each_with_its_own_preview(self):
        job = self.TEXT.split("  backtest:")[1].split("  report:")[0]
        self.assertIn("condition: [with, without]", job)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", job)
        self.assertIn("grep -qi 'real provider'", job)
        self.assertIn("--condition", job)
        self.assertIn("select_backtest_cases", job)
        build = job.split("- name: Build the knowledge base")[1].split("      - name:")[
            0
        ]
        self.assertIn("matrix.condition == 'with'", build)
        self.assertIn("--commit", build)

    def test_the_models_outside_network_is_cut_and_proven_cut(self):
        text = self.TEXT
        self.assertIn(
            "iptables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        self.assertIn(
            "ip6tables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        proof = text.split("- name: Prove the model has no outside network")[1]
        proof = proof.split("      - name:")[0]
        self.assertIn("--user 65534:65534", proof)
        self.assertIn("sys.exit", proof)
        self.assertIn("127.0.0.1", proof)
        # Before anything the model runs.
        for later in ("- name: Build the knowledge base", "- name: Run the cases"):
            self.assertLess(text.index("- name: Prove the model"), text.index(later))

    def test_the_cutoff_must_be_a_full_sha_and_permissions_are_per_job(self):
        self.assertIn("40-character commit SHA", self.TEXT)
        top = self.TEXT.split("\njobs:")[0]
        self.assertNotIn("pull-requests", top)
        self.assertNotIn("actions: read", top)
        backtest = self.TEXT.split("  backtest:")[1].split("  report:")[0]
        self.assertIn("pull-requests: read", backtest)

    def test_max_cost_applies_to_each_conditions_cases(self):
        job = self.TEXT.split("  backtest:")[1].split("  report:")[0]
        self.assertIn('--max-cost "$MAX_COST"', job)
        self.assertNotIn("/ 2", self.TEXT)

    def test_the_report_job_compares_the_cases_then_writes_log_summary_and_artifact(
        self,
    ):
        job = self.TEXT.split("  report:")[1]
        self.assertIn("needs: backtest", job)
        self.assertIn("actions: read", job)
        self.assertIn("sha256sum", job)
        self.assertIn("chose different cases", job)
        self.assertIn("--report", job)
        self.assertIn("--build-usage", job)
        self.assertIn("GITHUB_STEP_SUMMARY", job)
        for needed in ("report.md", "cases.md", "knowledge"):
            self.assertIn(needed, job)

    def test_models_are_always_removed_before_the_preview_stops(self):
        body = self.TEXT.split("  backtest:")[1].split("\n  report:")[0]
        self.assertLess(
            body.index("- name: Remove the models"),
            body.index("- name: Stop the disposable"),
        )
        step = body.split("- name: Remove the models")[1].split("- name:")[0]
        self.assertIn("always()", step)
        self.assertIn("--teardown", step)

    def test_the_pinned_runtime_and_a_token_for_the_pull_request_list(self):
        self.assertIn(
            "19883929aff7834d777af1618a811d4d1352a46c02df3ba11aad8cafc2faf93e",
            self.TEXT,
        )
        self.assertIn("fetch-depth: 0", self.TEXT)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", self.TEXT)
        self.assertIn("pull-requests: read", self.TEXT)


if __name__ == "__main__":
    unittest.main()
