"""Knowledge base backtest (Spec 013 K4, ADR 031 section 4).

Plain-English cases: knowledge-backtest-cases.md. No key, model or network:
the runner is driven with a stand-in `keeplane` command on a synthetic Git repo.
"""

import argparse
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
        "SelectionTests.test_the_most_recent_qualifying_commits_before_the_cutoff_are_chosen",
        "SelectionTests.test_fewer_cases_than_asked_for_fails_loudly",
    ],
    "KBT-02": [
        "RuleTests.test_the_scored_files_follow_the_rule",
        "SelectionTests.test_only_added_and_modified_scored_files_count",
    ],
    "KBT-03": ["RequirementTests.test_tags_suffix_paths_and_identifiers_are_removed"],
    "KBT-04": ["SelectionTests.test_a_requirement_that_names_a_scored_file_is_dropped"],
    "KBT-05": ["CaseFolderTests.test_the_folder_holds_the_parent_files_and_no_history"],
    "KBT-06": [
        "RunTests.test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases"
    ],
    "KBT-07": [
        "RunTests.test_without_the_knowledge_base_nothing_is_passed_and_nothing_is_found"
    ],
    "KBT-08": ["ScoreTests.test_f1_recall_and_precision"],
    "KBT-09": [
        "RunTests.test_excluded_paths_in_the_answer_are_dropped_before_scoring",
        "RunTests.test_an_answer_of_more_than_15_paths_scores_zero",
    ],
    "KBT-10": ["RunTests.test_both_conditions_are_run_and_scored_for_every_case"],
    "KBT-11": [
        "PassMarkTests.test_fewer_tokens_at_a_score_that_is_no_worse_passes",
        "PassMarkTests.test_a_tie_on_the_score_still_passes",
        "PassMarkTests.test_more_tokens_fails_naming_the_tokens",
        "PassMarkTests.test_a_worse_score_fails_naming_the_score",
        "PassMarkTests.test_both_parts_failing_says_both",
        "PassMarkTests.test_the_scores_are_compared_to_three_decimals",
        "PassMarkTests.test_no_verdict_cases",
    ],
    "KBT-12": [
        "RunTests.test_questions_are_counted_once_per_call_with_their_answer_size",
        "ReportTests.test_the_report_has_a_questions_table_with_estimated_tokens",
    ],
    "KBT-13": [
        "BudgetTests.test_the_limit_is_split_after_the_build_reserve",
        "BudgetTests.test_a_limit_over_15_or_not_above_the_reserve_is_refused",
        "BudgetTests.test_the_build_must_stay_in_its_reserve",
        "WorkflowTests.test_the_plan_summary_states_how_the_limit_works",
        "WorkflowTests.test_the_input_text_gives_the_current_build_reserve",
        "UsageTests.test_cache_parts_are_priced_when_given_and_all_input_at_list_otherwise",
    ],
    "KBT-14": [
        "RunTests.test_the_limit_stops_before_a_case_that_could_pass_it",
        "RunTests.test_the_limit_fails_closed_when_a_cost_cannot_be_estimated",
        "RunTests.test_a_run_with_no_limit_is_refused",
        "RunTests.test_the_first_case_is_assumed_to_cost_fifty_cents_and_the_margin_is_25_percent",
        "UsageTests.test_requests_that_did_not_report_tokens_make_the_usage_unreadable",
    ],
    "KBT-15": [
        "BaselineTests.test_a_matching_complete_baseline_is_accepted",
        "BaselineTests.test_any_differing_field_refuses_the_baseline",
        "BaselineTests.test_an_incomplete_baseline_is_refused",
        "BaselineTests.test_the_kept_run_must_be_the_named_run_and_the_same_work",
        "BaselineTests.test_the_timeout_in_the_key_is_the_one_the_run_used",
        "BaselineTests.test_earlier_paid_runs_on_the_same_cases_are_listed",
        "WorkflowTests.test_the_kept_run_must_be_this_workflow_by_hand_on_this_commit_and_repo",
        "WorkflowTests.test_the_report_job_revalidates_the_baseline_run",
    ],
    "KBT-16": [
        "RunTests.test_the_with_condition_needs_both_flags_and_a_working_server",
        "RunTests.test_an_index_built_at_another_commit_is_refused",
        "WorkflowTests.test_the_plan_job_proves_the_index_options_before_any_paid_job",
    ],
    "KBT-17": ["RunTests.test_no_secret_like_environment_variable_reaches_the_command"],
    "KBT-18": ["WorkflowTests.test_it_starts_only_by_hand_with_the_inputs"],
    "KBT-19": [
        "WorkflowTests.test_the_secret_is_named_once_in_the_first_step_and_masked",
        "WorkflowTests.test_a_single_quoted_container_script_has_no_apostrophe_inside",
        "WorkflowTests.test_every_run_script_is_valid_shell",
        "WorkflowTests.test_the_run_gets_no_key_and_no_artifact_holds_one",
    ],
    "KBT-20": ["WorkflowTests.test_the_models_outside_network_is_cut_and_proven_cut"],
    "KBT-21": [
        "WorkflowTests.test_the_target_repo_is_cloned_outside_the_workspace_with_full_blobs",
        "WorkflowTests.test_the_without_run_is_kept_for_90_days_and_can_be_reused",
        "WorkflowTests.test_the_spending_limit_is_planned_before_the_first_paid_step",
        "WorkflowTests.test_git_is_told_the_runner_owned_clone_is_safe_before_the_build_fetch",
    ],
    "KBT-22": [
        "ReportTests.test_the_report_names_the_baseline_run_and_earlier_paid_runs",
        "ReportTests.test_the_report_lists_the_requirements",
    ],
    "KBT-23": [
        "RunTests.test_failed_runs_give_no_verdict_and_show_their_exit_status",
        "RunTests.test_the_answer_is_read_only_from_the_final_text_not_tool_output",
    ],
}


def sh(repo, *args, env=None):
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env or GIT_ENV,
        check=True,
    )
    return done.stdout.strip()


def write(repo, path, text):
    target = Path(repo) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def commit(repo, subject, files, remove=(), author=("T", "t@example.test")):
    """One squash-style commit on main."""
    for path, text in files.items():
        write(repo, path, text)
    for path in remove:
        sh(repo, "rm", "-q", path)
    sh(repo, "add", "-A")
    env = {
        **GIT_ENV,
        "GIT_AUTHOR_NAME": author[0],
        "GIT_AUTHOR_EMAIL": author[1],
    }
    sh(repo, "commit", "-q", "-m", subject, env=env)
    return sh(repo, "rev-parse", "HEAD")


M = "mod/src/main/java/a/"


def make_history(root):
    """main with an initial commit and squash-merged pull requests 1 to 11."""
    repo = Path(root) / "repo"
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "main")
    write(repo, M + "Old.java", "class Old {}\n")
    write(repo, "README.md", "# repo\n")
    write(repo, "docs/knowledge/README.md", "# later knowledge base\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "start")
    commit(repo, "[Feature-1] Add first thing (#1)", {M + "One.java": "1\n"})
    commit(
        repo,
        "Docs only (#2)",
        {
            "docs/x.md": "x\n",
            "mod/src/test/java/a/XTest.java": "x\n",
            "NOTES.md": "n\n",
        },
    )
    commit(
        repo,
        "Replace the old module (#3)",
        {M + "Three.java": "3\n"},
        remove=[M + "Old.java"],
    )
    commit(
        repo,
        "Many files (#4)",
        {f"mod/src/main/java/many/M{i}.java": "m\n" for i in range(13)},
    )
    commit(
        repo,
        "Workflow only (#5)",
        {".github/workflows/w.yml": "w\n", "README.md": "# new\n"},
    )
    commit(
        repo,
        "[Fix-6][Core] Handle half a dozen cases (#6)",
        {
            M + "Six.java": "6\n",
            M + "One.java": "1 changed\n",
            "dolphinscheduler-ui/src/a.xml": "<a/>\n",
        },
    )
    commit(
        repo,
        "Seventh feature (#7)",
        {M + "Seven.java": "7\n", "mod/src/main/resources/application.yaml": "a: 1\n"},
    )
    commit(
        repo,
        "Bump a dependency (#8)",
        {"pom.xml": "<p/>\n"},
        author=("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com"),
    )
    commit(repo, "A direct push without a number", {M + "Nine.java": "9\n"})
    commit(repo, "Name the Eleven class here (#10)", {M + "Eleven.java": "e\n"})
    cutoff = sh(repo, "rev-parse", "HEAD")
    commit(repo, "Later change after the cutoff (#11)", {M + "Late.java": "l\n"})
    return repo, cutoff


def select(repo, cutoff, **kw):
    return sel.select_cases(repo, cutoff, **kw)


class RuleTests(unittest.TestCase):
    def test_the_scored_files_follow_the_rule(self):
        scored = [
            "a/src/main/java/A.java",
            "a/b.py",
            "x/m.xml",
            "x/a.yaml",
            "x/a.yml",
            "x/a.properties",
            "x/s.sql",
            "Top.java",
        ]
        unscored = [
            "a/src/test/java/ATest.java",  # test folder
            "a/test/A.java",
            "test/A.java",  # a test folder at the root
            "a/tests/b.py",
            "a/ATest.java",
            "a/ATests.java",
            "a/AIT.java",
            "a/test_b.py",
            "docs/A.java",
            ".github/workflows/w.yml",
            "dolphinscheduler-ui/src/a.xml",
            "README.md",
            "a/readme.md",
            "a/data.json",
            "a/Dockerfile",
            "a/app.ts",
        ]
        for path in scored:
            self.assertTrue(kb.is_scored(path), path)
        for path in unscored:
            self.assertFalse(kb.is_scored(path), path)

    def test_a_bot_is_a_name_or_email_with_a_marker(self):
        rule = kb.DOLPHINSCHEDULER
        for name, email in (
            ("dependabot[bot]", "x@y"),
            ("Dependabot", "x@y"),
            ("a", "renovate@x.test"),
            ("Renovate Bot", "x@y"),
            ("a", "1+x[bot]@users.noreply.github.com"),
        ):
            self.assertTrue(rule.is_bot(name, email), (name, email))
        self.assertFalse(rule.is_bot("Ada Lovelace", "ada@example.test"))

    def test_the_rule_round_trips_and_the_prompt_says_what_counts(self):
        rule = kb.Rule.from_dict(kb.DOLPHINSCHEDULER.to_dict())
        self.assertTrue(rule.is_scored("a/B.java"))
        self.assertIn(".java", rule.describe())
        self.assertIn("dolphinscheduler-ui/", rule.describe())
        with self.assertRaises(kb.BacktestError):
            kb.Rule.from_dict({"extensions": []})


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo, self.cutoff = make_history(self.tmp.name)

    def test_the_most_recent_qualifying_commits_before_the_cutoff_are_chosen(self):
        cases, base, cutoff, drops = select(self.repo, self.cutoff)
        # 11 is after the cutoff; 10 names its file; 9 has no number; 8 is a bot;
        # 5 and 2 score nothing; 4 has 13 files.
        self.assertEqual([c["pr"] for c in cases], [7, 6, 3, 1])
        self.assertEqual([d["pr"] for d in drops], [10])
        self.assertEqual(cutoff, self.cutoff)
        self.assertEqual(base, sh(self.repo, "rev-parse", cases[-1]["commit"] + "^1"))
        for case in cases:
            self.assertEqual(
                case["parent_commit"], sh(self.repo, "rev-parse", case["commit"] + "^1")
            )

    def test_fewer_cases_than_asked_for_fails_loudly(self):
        saved = Path(self.tmp.name) / "c.md"
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.support.select_backtest_cases",
                "--repo",
                str(self.repo),
                "--cutoff",
                self.cutoff,
                "--cases",
                str(saved),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )
        self.assertEqual(done.returncode, 2)
        self.assertIn("Only 4 pull requests qualify", done.stderr)
        self.assertFalse(saved.exists())

    def test_the_command_line_writes_the_cases_file(self):
        saved = Path(self.tmp.name) / "backtest/cases.md"
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tests.support.select_backtest_cases",
                "--repo",
                str(self.repo),
                "--cutoff",
                self.cutoff,
                "--branch",
                "main",
                "--count",
                "4",
                "--cases",
                str(saved),
            ],
            capture_output=True,
            text=True,
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Selected 4 cases", done.stdout)
        self.assertEqual(len(kb.read_cases(saved)["cases"]), 4)
        self.assertNotIn("Seven.java", done.stdout)

    def test_only_added_and_modified_scored_files_count(self):
        cases, *_ = select(self.repo, self.cutoff)
        by_pr = {
            c["pr"]: kb.scored_files(self.repo, c["parent_commit"], c["commit"])
            for c in cases
        }
        self.assertEqual(by_pr[3], [M + "Three.java"])  # Old.java was deleted
        self.assertEqual(by_pr[6], [M + "One.java", M + "Six.java"])  # not the UI file
        self.assertEqual(
            by_pr[7], [M + "Seven.java", "mod/src/main/resources/application.yaml"]
        )

    def test_count_limits_the_cases_and_the_base_is_the_earliest_parent(self):
        cases, base, _, _ = select(self.repo, self.cutoff, count=2)
        self.assertEqual([c["pr"] for c in cases], [7, 6])
        self.assertEqual(base, cases[-1]["parent_commit"])

    def test_a_requirement_that_names_a_scored_file_is_dropped(self):
        cases, _, _, drops = select(self.repo, self.cutoff)
        self.assertNotIn(10, [c["pr"] for c in cases])
        self.assertEqual(drops[0]["reason"], "requirement names a scored file")
        path = Path(self.tmp.name) / "cases.md"
        sel.write_cases(path, cases, "b" * 40, self.cutoff, drops=drops, branch="main")
        text = path.read_text()
        self.assertIn("Dropped by rule: 1", text)
        self.assertIn("- #10: requirement names a scored file", text)
        self.assertEqual(kb.read_cases(path)["drops"], drops)

    def test_the_cases_file_holds_no_answers_and_round_trips(self):
        cases, base, cutoff, drops = select(self.repo, self.cutoff)
        path = Path(self.tmp.name) / "backtest/cases.md"
        sel.write_cases(path, cases, base, cutoff, drops=drops, branch="main")
        text = path.read_text()
        self.assertIn("| PR | Commit | Parent commit | Requirement |", text)
        self.assertNotIn("scored_files", text)
        self.assertNotIn("Seven.java", text)
        document = kb.read_cases(path)
        self.assertEqual(document["cases"], cases)
        self.assertEqual(document["base_commit"], base)
        self.assertEqual(
            kb.Rule.from_dict(document["rule"]).to_dict(), kb.DOLPHINSCHEDULER.to_dict()
        )

    def test_no_qualifying_commit_is_an_error(self):
        with self.assertRaises(kb.BacktestError):
            select(
                self.repo,
                self.cutoff,
                count=1,
                rule=kb.Rule((".nothing",), (), (), (), ()),
            )

    def test_a_cases_file_without_a_json_block_is_refused(self):
        path = Path(self.tmp.name) / "c.md"
        path.write_text("# nothing\n")
        with self.assertRaises(kb.BacktestError):
            kb.read_cases(path)

    def test_the_selection_reads_git_only(self):
        text = (ROOT / "tests/support/select_backtest_cases.py").read_text()
        self.assertNotIn("urllib", text)
        self.assertNotIn("api.github.com", text)


class RequirementTests(unittest.TestCase):
    def test_tags_suffix_paths_and_identifiers_are_removed(self):
        cases = {
            "[Fix-1886] [Kubernetes] Helm configuration issues and K8S CI (#18868)": "Helm configuration issues and",
            "[Fix-18776][DAO] Fix @Param name of K8sNamespaceMapper#queryByNamespaceCode (#18777)": "Fix @Param name of",
            "[Fix-18697][TaskPlugin] Fix DinkyTask worker interrupt leak (#18771)": "Fix worker interrupt leak",
            "[Chore] Update `fooBar()` in components/cli/x.py and see https://e.test/x (#5)": "Update in and see",
            "Use snake_case names and a.b.c plus node.js (#6)": "Use names and plus",
            "Fix NPE when ${msg} is empty (#7)": "Fix when $msg is empty",
        }
        for subject, expected in cases.items():
            self.assertEqual(sel.requirement_for(subject), expected, subject)

    def test_braces_and_control_characters_never_reach_the_runtime(self):
        text = sel.requirement_for("Use env\x00 {env:HOME} and {file:x} now (#1)")
        self.assertNotIn("{", text)
        self.assertNotIn("}", text)
        self.assertNotIn("\x00", text)

    def test_a_requirement_is_at_most_600_characters_and_cut_at_a_word(self):
        text = sel.requirement_for("word " * 400 + "(#1)")
        self.assertLessEqual(len(text), 600)
        self.assertTrue(text.endswith("word"))

    def test_an_empty_subject_gives_nothing(self):
        self.assertEqual(sel.requirement_for(None), "")
        self.assertEqual(sel.requirement_for("[Fix-1][Api] `x` (#2)"), "")


class ScoreTests(unittest.TestCase):
    def test_f1_recall_and_precision(self):
        f1, recall, precision = kb.score(["a", "b", "c", "d"], ["a", "b"])
        self.assertAlmostEqual(recall, 1.0)
        self.assertAlmostEqual(precision, 0.5)
        self.assertAlmostEqual(f1, 2 * 0.5 * 1.0 / 1.5)
        self.assertEqual(kb.score(["x"], ["a"]), (0.0, 0.0, 0.0))
        self.assertEqual(kb.score([], ["a"]), (0.0, 0.0, 0.0))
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
        self.assertEqual(kb.parse_answer("I could not decide."), ([], False))
        self.assertEqual(kb.parse_answer('{"files": "a.py"}'), ([], False))

    def test_usage_is_read_like_the_real_task_set_reads_it(self):
        from tests.real_tasks import run as real

        out = subprocess.run(
            [sys.executable, str(FAKE), "usage"],
            env={**os.environ, "FAKE_STATE": "/nonexistent"},
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        self.assertEqual(kb.parse_usage(out), real.parse_usage(out))


def run_record(pr, condition, f1, tokens=1000, exit_status=0, **extra):
    return {
        "pr": pr,
        "condition": condition,
        "files": ["a"],
        "parsed": True,
        "f1": f1,
        "recall": f1,
        "precision": f1,
        "input_tokens": tokens,
        "output_tokens": 10,
        "cost_usd": "0.5",
        "cost_note": None,
        "seconds": 1.0,
        "exit_status": exit_status,
        "models": ["m"],
        **extra,
    }


def cohort(condition, f1s, tokens=1000, **extra):
    return [run_record(i, condition, f, tokens, **extra) for i, f in enumerate(f1s)]


class UsageTests(unittest.TestCase):
    TABLE = (
        "Your usage for today and this month\n\n"
        "Model  Period      Input tokens  Output tokens  Estimated cost\n"
        "m      Today                 10              1  n/a\n"
        "       This month            10              1  n/a\n"
    )

    def test_requests_that_did_not_report_tokens_make_the_usage_unreadable(self):
        self.assertEqual(kb.parse_usage(self.TABLE), {"m": (10, 1)})
        note = "m: 2 requests didn't report tokens, so its totals may be low."
        with self.assertRaises(kb.UsageUnavailable):
            kb.parse_usage(self.TABLE + "\n" + note)
        with self.assertRaises(kb.UsageUnavailable):
            kb.parse_usage(
                self.TABLE
                + "\nm: 1 request didn't report tokens, so its totals may be low."
            )

    def test_cache_parts_are_priced_when_given_and_all_input_at_list_otherwise(self):
        with TemporaryDirectory() as tmp:
            prices = BudgetTests().prices(tmp, "1000000", "0")
            self.assertEqual(prices.cost("claude-test", 1000, 0), Decimal(1000))
            # 400 plain, 200 written (x1.25), 400 read (x0.1) of 1,000.
            self.assertEqual(
                prices.cost("claude-test", 1000, 0, cache_write=200, cache_read=400),
                Decimal(400 + 250 + 40),
            )
            self.assertIsNone(prices.cost("claude-test", 100, 0, cache_write=200))


class PassMarkTests(unittest.TestCase):
    def test_fewer_tokens_at_a_score_that_is_no_worse_passes(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 750), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, True)
        self.assertEqual(
            text,
            "Pass: the knowledge base used 25.0% fewer input tokens at a score that "
            "is no worse (mean F1 0.500 with, 0.400 without). "
            "A difference this small over 2 cases from one run is not proof.",
        )

    def test_a_tie_on_the_score_still_passes(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.3, 0.3], 900), cohort("without", [0.3, 0.3], 1000), 2
        )
        self.assertIs(passed, True)
        self.assertIn("mean F1 0.300 with, 0.300 without", text)

    def test_more_tokens_fails_naming_the_tokens(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 1500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertTrue(text.startswith("Fail: it used 50.0% more input tokens"))
        self.assertIn("the score was no worse", text)
        passed, text = kb.pass_mark(
            cohort("with", [0.5, 0.5], 1000), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertIn("did not use fewer input tokens (the same number", text)

    def test_a_worse_score_fails_naming_the_score(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.2, 0.2], 500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertEqual(
            text,
            "Fail: the score was worse (mean F1 0.200 with, 0.400 without), "
            "although it used 50.0% fewer input tokens. "
            "A difference this small over 2 cases from one run is not proof.",
        )

    def test_both_parts_failing_says_both(self):
        passed, text = kb.pass_mark(
            cohort("with", [0.2, 0.2], 1500), cohort("without", [0.4, 0.4], 1000), 2
        )
        self.assertIs(passed, False)
        self.assertIn("used 50.0% more input tokens and the score was worse", text)
        self.assertTrue(text.endswith("is not proof."))

    def test_the_scores_are_compared_to_three_decimals(self):
        # 0.4996 and 0.5003 round to 0.500 on both sides: a tie, so it passes.
        passed, _ = kb.pass_mark(
            cohort("with", [0.4996], 10), cohort("without", [0.5003], 20), 1
        )
        self.assertIs(passed, True)
        passed, _ = kb.pass_mark(
            cohort("with", [0.4994], 10), cohort("without", [0.5003], 20), 1
        )
        self.assertIs(passed, False)

    def test_no_verdict_cases(self):
        good_with, good_without = (
            cohort("with", [0.5, 0.5]),
            cohort("without", [0.4, 0.4]),
        )
        for with_, without, count, words in (
            (
                cohort("with", [0.5, 0.5], exit_status=1),
                good_without,
                2,
                "1 run failed or timed out" if False else "2 runs failed",
            ),
            (
                good_with,
                cohort("without", [0.4, 0.4], exit_status="timeout"),
                2,
                "2 runs failed",
            ),
            (
                cohort("with", [0.5, 0.5], tokens=None),
                good_without,
                2,
                "no token count",
            ),
            (good_with, good_without[:1], 2, "Only 1 of 2 cases"),
            (
                cohort("with", [0.09, 0.0]),
                cohort("without", [0.05, 0.0]),
                2,
                "below 0.10",
            ),
        ):
            passed, text = kb.pass_mark(with_, without, count)
            self.assertIsNone(passed, text)
            self.assertIn(words, text)
            self.assertNotIn("Pass:", text)
            self.assertNotIn("Fail:", text)
        # One of two below 0.10 is still a verdict.
        passed, _ = kb.pass_mark(
            cohort("with", [0.2, 0.2], 500), cohort("without", [0.05, 0.05], 1000), 2
        )
        self.assertIs(passed, True)
        # Exactly 0.10 is not below 0.10.
        passed, _ = kb.pass_mark(
            cohort("with", [0.1]), cohort("without", [0.05], 2000), 1
        )
        self.assertIs(passed, True)


class CaseFolderTests(unittest.TestCase):
    def test_the_folder_holds_the_parent_files_and_no_history(self):
        with TemporaryDirectory() as tmp:
            repo, cutoff = make_history(tmp)
            cases, *_ = select(repo, cutoff)
            case = next(c for c in cases if c["pr"] == 3)
            folder = Path(tmp) / "case"
            kb.make_case_folder(repo, case["parent_commit"], folder)
            self.assertEqual(sh(folder, "rev-list", "--count", "--all"), "1")
            self.assertEqual(sh(folder, "log", "--format=%s"), "Starting point")
            self.assertTrue((folder / (M + "Old.java")).is_file())
            self.assertFalse((folder / (M + "Three.java")).exists())  # the change
            self.assertFalse((folder / (M + "Late.java")).exists())  # later history
            self.assertFalse((folder / "docs/knowledge").exists())
            self.assertEqual(sh(folder, "status", "--porcelain"), "")

    def test_the_staged_knowledge_base_has_no_backtest_folder_or_links(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "kb"
            write(source, "README.md", "# kb\n")
            write(source, "components.md", "a\n")
            write(source, "backtest/cases.md", "mod/Secret.java\n")
            (source / "link").symlink_to("backtest/cases.md")
            staged = kb.stage_knowledge(source, Path(tmp) / "staged")
            names = sorted(
                str(p.relative_to(staged)) for p in staged.rglob("*") if p.is_file()
            )
            self.assertEqual(names, ["README.md", "components.md"])
            self.assertFalse((staged / "backtest").exists())

    def test_the_staged_index_has_regular_files_only(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "ix"
            write(source, "manifest.json", "{}")
            write(source, "uses.jsonl", "x\n")
            (source / "link").symlink_to("uses.jsonl")
            staged = kb.stage_index(source, Path(tmp) / "staged")
            names = sorted(p.name for p in staged.rglob("*") if p.is_file())
            self.assertEqual(names, ["manifest.json", "uses.jsonl"])

    def test_a_folder_that_is_not_a_knowledge_base_or_index_is_refused(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(kb.BacktestError):
                kb.stage_knowledge(tmp, Path(tmp) / "out")
            with self.assertRaises(kb.BacktestError):
                kb.stage_index(tmp, Path(tmp) / "out")

    def test_the_prompt_asks_for_no_changes_and_a_json_answer(self):
        prompt = kb.prompt_for("do the thing")
        self.assertIn("without changing it", prompt)
        self.assertIn('{"files": [', prompt)
        self.assertIn("at most 15", prompt)
        self.assertIn(".java", prompt)
        self.assertIn("dolphinscheduler-ui/", prompt)
        self.assertTrue(prompt.endswith("Requirement: do the thing"))


class Rehearsal:
    """A backtest run with the stand-in command on the synthetic repo."""

    def __init__(self, test, answers, tokens="1000,200", price=("1", "1"), **options):
        self.test = test
        tmp = TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo, self.cutoff = make_history(self.root)
        cases, base, cutoff, drops = select(self.repo, self.cutoff, count=3)
        self.cases = cases
        self.base = base
        self.cases_file = self.root / "inputs/cases.md"
        sel.write_cases(self.cases_file, cases, base, cutoff, drops=drops)
        self.knowledge = self.root / "knowledge"
        write(self.knowledge, "README.md", "# overview\n")
        write(self.knowledge, "components.md", "src\n")
        write(self.knowledge, "backtest/cases.md", self.cases_file.read_text())
        self.index = self.root / "index"
        write(self.index, "manifest.json", json.dumps({"commit": base}))
        write(self.index, "uses.jsonl", "{}\n")
        self.prices = self.root / "prices.json"
        self.prices.write_text(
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
        arguments = {
            "max-cost": "15",
            **{k.replace("_", "-"): v for k, v in options.items()},
        }
        self.options = kb.add_arguments(argparse.ArgumentParser()).parse_args(
            [
                "--cases",
                str(self.cases_file),
                "--model",
                "claude-test",
                "--out",
                str(self.out),
                "--knowledge",
                str(self.knowledge),
                "--index",
                str(self.index),
                "--repo",
                str(self.repo),
                "--price-list",
                str(self.prices),
                "--keeplane",
                f"{sys.executable} {FAKE}",
                "--keep-privileges",
                *[
                    str(x)
                    for key, value in arguments.items()
                    for x in ("--" + key, value)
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
    def rehearse(self, **kw):
        return Rehearsal(self, {"with": [], "without": []}, **kw)

    def test_both_conditions_are_run_and_scored_for_every_case(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {"with": [M + "Seven.java"], "without": [M + "Seven.java", "x.py", "y.py"]}
        )
        self.assertIsInstance(r.run(), str)
        runs = r.results["runs"]
        self.assertEqual(len(runs), 6)
        seven = {x["condition"]: x for x in runs if x["pr"] == 7}
        # PR 7 scored two files (Seven.java and application.yaml).
        self.assertAlmostEqual(seven["with"]["f1"], 2 / 3)
        self.assertEqual(seven["with"]["input_tokens"], 1000)
        self.assertEqual(seven["with"]["output_tokens"], 200)
        self.assertEqual(seven["with"]["models"], ["claude-test"])
        self.assertEqual(Decimal(seven["with"]["cost_usd"]), Decimal("0.0012"))
        self.assertIn("n = 3, single run", (r.out / "report.md").read_text())

    def test_excluded_paths_in_the_answer_are_dropped_before_scoring(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": [
                    M + "Seven.java",
                    "docs/x.md",
                    "mod/src/test/java/a/XTest.java",
                    "README.md",
                    "dolphinscheduler-ui/src/a.xml",
                ],
                "without": [],
            }
        )
        r.options.condition = "with"
        r.run()
        seven = next(x for x in r.results["runs"] if x["pr"] == 7)
        self.assertEqual(seven["files"], [M + "Seven.java"])

    def test_an_answer_of_more_than_15_paths_scores_zero(self):
        r = self.rehearse()
        r.env["FAKE_ANSWERS"] = json.dumps(
            {
                "with": [M + "Seven.java"] + [f"s/F{i}.java" for i in range(15)],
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
            self.assertIsNone(seen["index"])
            self.assertNotIn("--knowledge", seen["argv"])
            self.assertNotIn("--index", seen["argv"])
            self.assertFalse(seen["repo_has_knowledge"])

    def test_the_with_condition_points_outside_the_case_folder_and_hides_the_cases(
        self,
    ):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for seen in r.seen:
            self.assertNotIn(seen["cwd"], seen["knowledge"])
            self.assertNotIn(seen["cwd"], seen["index"])
            self.assertEqual(seen["knowledge_files"], ["README.md", "components.md"])
            self.assertEqual(seen["index_files"], ["manifest.json", "uses.jsonl"])
            self.assertFalse(seen["repo_has_knowledge"])
            self.assertNotIn("cases.md", " ".join(seen["files"]))
            self.assertEqual(seen["commits"], "1")
            joined = " ".join(seen["argv"])
            self.assertNotIn("Seven.java", joined)
            self.assertNotIn("cases.md", joined)

    def test_no_secret_like_environment_variable_reaches_the_command(self):
        r = self.rehearse()
        r.run()
        for seen in r.seen:
            self.assertNotIn("LIVE_ANTHROPIC_API_KEY", seen["env_names"])
        self.assertNotIn("sk-should-never", json.dumps(r.results))

    def test_the_limit_stops_before_a_case_that_could_pass_it(self):
        # $1 per 1M input tokens: a case (two runs) costs $2.
        r = self.rehearse(tokens="1000000,0", max_cost="5")
        self.assertIsInstance(r.run(), str)
        results = r.results
        # After two cases $4 is spent and a third ($2) could pass $5.
        self.assertEqual({x["pr"] for x in results["runs"]}, {7, 6})
        self.assertIn("Stopped before PR #3", results["stopped"])
        report = (r.out / "report.md").read_text()
        self.assertIn("No verdict: the spending limit stopped the run.", report)
        self.assertNotIn("Pass:", report)

    def test_the_first_case_is_assumed_to_cost_fifty_cents_and_the_margin_is_25_percent(
        self,
    ):
        # The first case needs 1.25 x $0.50 = $0.625 of room.
        r = self.rehearse(tokens="1000000,0", max_cost="0.6")
        r.run()
        self.assertEqual(r.results["runs"], [])
        self.assertIn("Stopped before PR #7", r.results["stopped"])
        self.assertIn("25% over the dearest case", r.results["stopped"])
        # $4.5 is exactly enough to start a second case after a $2 first one.
        r = self.rehearse(tokens="1000000,0", max_cost="4.5")
        r.run()
        self.assertEqual({x["pr"] for x in r.results["runs"]}, {7, 6})
        r = self.rehearse(tokens="1000000,0", max_cost="4.49")
        r.run()
        self.assertEqual({x["pr"] for x in r.results["runs"]}, {7})

    def test_the_limit_reached_exactly_also_stops(self):
        r = self.rehearse(tokens="1000000,0", max_cost="2")
        r.run()
        self.assertEqual(len(r.results["runs"]), 2)

    def test_the_limit_fails_closed_when_a_cost_cannot_be_estimated(self):
        r = self.rehearse()
        r.env["FAKE_SILENT"] = "1"
        r.run()
        self.assertEqual(len(r.results["runs"]), 1)
        self.assertIn("could not be estimated", r.results["stopped"])

    def test_a_run_with_no_limit_is_refused(self):
        r = self.rehearse()
        r.options.max_cost = None
        with self.assertRaises(kb.BacktestError):
            r.run()
        r = self.rehearse()
        r.options.max_cost = Decimal("15.01")
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())

    def test_the_run_says_its_expected_cost_and_limit_first(self):
        import contextlib
        import io

        r = self.rehearse()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            r.run()
        first = out.getvalue().splitlines()[0]
        self.assertTrue(first.startswith("Expected cost about $"), first)
        self.assertIn("stops at $15.0000", first)

    def test_failed_runs_give_no_verdict_and_show_their_exit_status(self):
        r = self.rehearse()
        r.env["FAKE_EXIT"] = "3"
        r.run()
        report = (r.out / "report.md").read_text()
        self.assertIn("6 runs failed or timed out, so there is no verdict.", report)
        self.assertNotIn("Pass:", report)
        self.assertNotIn("Fail:", report)
        self.assertIn("| Exit |", report)
        self.assertTrue(all(x["exit_status"] == 3 for x in r.results["runs"]))

    def test_the_answer_is_read_only_from_the_final_text_not_tool_output(self):
        r = self.rehearse()
        r.options.condition = "with"
        r.run()
        for run in r.results["runs"]:
            self.assertNotIn("from_tool_output.py", run["files"])

    def test_questions_are_counted_once_per_call_with_their_answer_size(self):
        r = self.rehearse()
        r.run()
        for run in r.results["runs"]:
            questions = run["questions"]
            if run["condition"] == "without":
                self.assertEqual(run["knowledge_calls"], 0)
                self.assertTrue(all(v["calls"] == 0 for v in questions.values()))
                continue
            self.assertEqual(questions["kb_uses"], {"calls": 2, "chars": 120})
            self.assertEqual(questions["kb_touches"], {"calls": 1, "chars": 400})
            self.assertEqual(questions["kb_tests_for"], {"calls": 0, "chars": 0})
            self.assertEqual(run["knowledge_calls"], 3)
        report = (r.out / "report.md").read_text()
        self.assertIn("Knowledge tools used in 3 of 3 cases.", report)

    def test_tool_names_match_by_their_end_and_other_tools_are_ignored(self):
        event = lambda name, i: json.dumps(
            {
                "type": "tool_use",
                "part": {"id": i, "tool": name, "state": {"output": "ab"}},
            }
        )
        out = "\n".join(
            [
                event("keeplane_knowledge_kb_uses", "1"),
                event("kb_touches", "2"),
                event("grep", "3"),
                event("keeplane_knowledge_other_kb_usesx", "4"),
            ]
        )
        usage = kb.tool_usage(out)
        self.assertEqual(usage["kb_uses"], {"calls": 1, "chars": 2})
        self.assertEqual(usage["kb_touches"], {"calls": 1, "chars": 2})
        self.assertEqual(sum(v["calls"] for v in usage.values()), 2)

    def test_the_with_condition_needs_both_flags_and_a_working_server(self):
        for variable in (
            "FAKE_NO_FLAG",
            "FAKE_NO_INDEX_FLAG",
            "FAKE_NO_SERVER",
            "FAKE_FOUR_TOOLS",
        ):
            r = self.rehearse()
            r.env[variable] = "1"
            with self.assertRaises(kb.BacktestError, msg=variable):
                r.run()
            self.assertFalse(r.log.exists(), variable)

    def test_the_without_condition_does_not_need_the_server(self):
        r = self.rehearse()
        r.env["FAKE_NO_SERVER"] = "1"
        r.options.condition = "without"
        self.assertIsInstance(r.run(), str)

    def test_an_index_built_at_another_commit_is_refused(self):
        r = self.rehearse()
        write(r.index, "manifest.json", json.dumps({"commit": "0" * 40}))
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())
        r = self.rehearse()
        write(r.index, "manifest.json", "{}")
        with self.assertRaises(kb.BacktestError):
            r.run()
        r = self.rehearse()
        write(r.index, "manifest.json", json.dumps({"commit": r.base[:12]}))
        with self.assertRaises(kb.BacktestError):  # a prefix is not the commit
            r.run()

    def test_a_model_without_a_list_price_starts_nothing(self):
        r = self.rehearse()
        r.options.model = "claude-unknown"
        with self.assertRaises(kb.BacktestError):
            r.run()
        self.assertFalse(r.log.exists())

    def test_the_with_condition_needs_a_knowledge_base_and_an_index(self):
        for name in ("knowledge", "index"):
            r = self.rehearse()
            setattr(r.options, name, None)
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


class BudgetTests(unittest.TestCase):
    def prices(self, tmp, input_price="1", output_price="5"):
        path = Path(tmp) / "p.json"
        path.write_text(
            json.dumps(
                {
                    "date": "d",
                    "prices": [
                        {
                            "provider": "x",
                            "model": "claude-test",
                            "input_per_million": input_price,
                            "output_per_million": output_price,
                        }
                    ],
                }
            )
        )
        return kb.Prices(path)

    def test_the_limit_is_split_after_the_build_reserve(self):
        with TemporaryDirectory() as tmp:
            prices = self.prices(tmp)
            plan = kb.plan_budget("15", False, prices, "claude-test")
            self.assertEqual(plan["job_share"], "7.00")
            self.assertEqual(plan["conditions"], ["with", "without"])
            self.assertEqual(plan["build_reserve"], "0.50")
            # 20 cases x (250,000 in, 3,000 out) at $1 / $5 per million, twice, plus the reserve.
            self.assertEqual(plan["expected_per_condition"], "5.30")
            self.assertEqual(plan["expected_cost"], "11.10")
            reused = kb.plan_budget("15", True, prices, "claude-test")
            self.assertEqual(reused["job_share"], "7.00")  # not raised by reuse
            self.assertEqual(reused["conditions"], ["with"])
            self.assertEqual(reused["expected_cost"], "5.80")
            odd = kb.plan_budget("12.35", False, prices, "claude-test")
            self.assertEqual(odd["job_share"], "5.50")  # rounded down to 50 cents

    def test_a_limit_over_15_or_not_above_the_reserve_is_refused(self):
        with TemporaryDirectory() as tmp:
            prices = self.prices(tmp)
            for bad in ("15.01", "100", "0", "-3", "1", "0.5", "abc", "NaN"):
                with self.assertRaises(kb.BacktestError, msg=bad):
                    kb.plan_budget(bad, False, prices, "claude-test")
            with self.assertRaises(kb.BacktestError):  # one condition can't finish
                kb.plan_budget("8", False, prices, "claude-test")
            with self.assertRaises(kb.BacktestError):
                kb.plan_budget("15", False, prices, "claude-unknown")

    def test_the_plan_command_prints_json(self):
        with TemporaryDirectory() as tmp:
            self.prices(tmp)
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/knowledge_backtest.py"),
                    "--plan",
                    "--max-total-usd",
                    "15",
                    "--model",
                    "claude-test",
                    "--price-list",
                    str(Path(tmp) / "p.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["job_share"], "7.00")
            done = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "components/cli/knowledge_backtest.py"),
                    "--plan",
                    "--max-total-usd",
                    "16",
                    "--model",
                    "claude-test",
                    "--price-list",
                    str(Path(tmp) / "p.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(done.returncode, 2)

    def test_the_build_must_stay_in_its_reserve(self):
        with TemporaryDirectory() as tmp:
            self.prices(tmp, "1000", "1000")
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"claude-test": [100, 10]}))
            after.write_text(json.dumps({"claude-test": [1100, 210]}))  # $1.20
            options = argparse.Namespace(
                build_usage=(before, after),
                price_list=str(Path(tmp) / "p.json"),
                reserve=Decimal(2),
            )
            self.assertIn("$1.2000", kb.check_build_cost(options))
            options.reserve = Decimal(1)
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)
            after.write_text(json.dumps({"claude-test": [50, 5]}))  # month rolled over
            options.reserve = Decimal(2)
            with self.assertRaises(kb.BacktestError):
                kb.check_build_cost(options)


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        repo, cutoff = make_history(self.root)
        cases, base, cut, drops = select(repo, cutoff, count=3)
        self.cases = cases
        self.cases_file = self.root / "cases.md"
        sel.write_cases(self.cases_file, cases, base, cut, drops=drops)
        self.kept = self.root / "kept"
        self.kept.mkdir()

    def options(self, **over):
        values = {
            "cases": self.cases_file,
            "model": "claude-test",
            "runtime_version": "2.0.27",
            "runtime_sha256": "r" * 64,
            "harness_commit": "h" * 40,
            "timeout": 300,
            "write_key": self.kept / "baseline-key.json",
            "out": self.kept,
            "run_id": "123",
            "check_baseline": self.kept,
            "baseline_run": "123",
        }
        values.update(over)
        return argparse.Namespace(**values)

    def keep(self, runs=None, **results):
        runs = runs or [
            run_record(c["pr"], "without", 0.4, models=["claude-test-2026"])
            for c in self.cases
        ]
        document = {
            "conditions": ["without"],
            "stopped": None,
            "case_count": len(self.cases),
            "runs": runs,
            "model": "claude-test",
            "cases_sha256": kb.file_sha256(self.cases_file),
            "base_commit": kb.read_cases(self.cases_file)["base_commit"],
            "timeout": 300,
            **results,
        }
        (self.kept / "results.json").write_text(json.dumps(document))
        kb.write_key(self.options())

    def test_a_matching_complete_baseline_is_accepted(self):
        self.keep()
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        self.assertEqual(saved["run_id"], "123")
        for field in (
            "model",
            "resolved_models",
            "cases_sha256",
            "prompt_sha256",
            "runtime_version",
            "runtime_sha256",
            "runtime_settings_sha256",
            "per_case_timeout",
            "harness_commit",
            "cutoff",
        ):
            self.assertIn(field, saved["key"])
        self.assertEqual(saved["key"]["resolved_models"], ["claude-test-2026"])
        self.assertIn("matches", kb.check_baseline(self.options()))

    def test_any_differing_field_refuses_the_baseline(self):
        self.keep()
        for over in (
            {"model": "claude-other"},
            {"runtime_version": "2.0.28"},
            {"runtime_sha256": "s" * 64},
            {"harness_commit": "i" * 40},
            {"timeout": 200},
        ):
            with self.assertRaises(kb.BacktestError, msg=str(over)):
                kb.check_baseline(self.options(**over))
        # A different cases file (another cutoff, rule or requirement text).
        self.cases_file.write_text(self.cases_file.read_text() + "\n")
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())
        # A changed key file.
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        saved["key"]["prompt_sha256"] = "0" * 64
        (self.kept / "baseline-key.json").write_text(json.dumps(saved))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())

    def test_an_incomplete_baseline_is_refused(self):
        full = [run_record(c["pr"], "without", 0.4, models=["m"]) for c in self.cases]
        for runs, extra in (
            (full[:2], {}),  # a case missing
            (
                [
                    *full[:2],
                    run_record(
                        full[2]["pr"],
                        "without",
                        0.4,
                        exit_status="timeout",
                        models=["m"],
                    ),
                ],
                {},
            ),
            (
                [
                    *full[:2],
                    run_record(
                        full[2]["pr"], "without", 0.4, tokens=None, models=["m"]
                    ),
                ],
                {},
            ),
            (full, {"stopped": "Stopped before PR #3"}),
            (full, {"conditions": ["with", "without"]}),
        ):
            self.keep(runs, **extra)
            with self.assertRaises(kb.BacktestError):
                kb.check_baseline(self.options())

    def test_the_kept_run_must_be_the_named_run_and_the_same_work(self):
        self.keep()
        with self.assertRaises(kb.BacktestError):  # another run's key
            kb.check_baseline(self.options(baseline_run="124"))
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options(baseline_run=None))
        for field, value in (
            ("model", "claude-other"),
            ("cases_sha256", "0" * 64),
            ("base_commit", "f" * 40),
            ("timeout", 60),
        ):
            self.keep(**{field: value})
            with self.assertRaises(kb.BacktestError, msg=field):
                kb.check_baseline(self.options())

    def test_the_timeout_in_the_key_is_the_one_the_run_used(self):
        self.keep(timeout=120)
        saved = json.loads((self.kept / "baseline-key.json").read_text())
        self.assertEqual(saved["key"]["per_case_timeout"], 120)
        with self.assertRaises(kb.BacktestError):  # this run would use 300
            kb.check_baseline(self.options())

    def test_a_missing_key_or_results_is_refused(self):
        with self.assertRaises(kb.BacktestError):
            kb.check_baseline(self.options())

    def test_the_prompt_hash_changes_with_the_prompt(self):
        a = kb.prompt_hash()
        other = kb.Rule(("a",), ("x/",), (), (), ())
        self.assertNotEqual(a, kb.prompt_hash(other))

    def test_earlier_paid_runs_on_the_same_cases_are_listed(self):
        self.keep()
        sha = kb.file_sha256(self.cases_file)
        keys = []
        for run_id, cases_sha in (("5", sha), ("9", sha), ("7", "other"), ("123", sha)):
            path = self.root / f"k{run_id}.json"
            path.write_text(
                json.dumps({"key": {"cases_sha256": cases_sha}, "run_id": run_id})
            )
            keys.append(path)
        odd = self.root / "odd.json"
        odd.write_text(json.dumps({"key": {"cases_sha256": sha}, "run_id": "abc"}))
        keys += [odd, self.root / "missing.json"]
        self.assertEqual(kb.earlier_runs(keys, sha, "123"), ["5", "9"])


class ReportTests(unittest.TestCase):
    def document(self, condition, f1s, tokens=1000, **extra):
        runs = cohort(condition, f1s, tokens)
        for run in runs:
            run["questions"] = {
                "kb_uses": {"calls": 2, "chars": 400},
                "kb_touches": {"calls": 1, "chars": 41},
            }
            run["knowledge_calls"] = 3 if condition == "with" else 0
        return {
            "model": "m",
            "base_commit": "b" * 40,
            "cutoff_commit": "c" * 40,
            "cases_sha256": "a" * 64,
            "timeout": 300,
            "price_list_date": "2026-11-09",
            "conditions": [condition],
            "case_count": len(f1s),
            "stopped": None,
            "runs": runs,
            "cases": [
                {"pr": pr, "scored_files": ["x", "y"], "requirement": f"Fix thing {pr}"}
                for pr in range(len(f1s))
            ],
            **extra,
        }

    def test_the_report_has_totals_a_per_case_table_n_and_the_pass_mark(self):
        text = kb.build_report(
            [
                self.document("with", [0.5, 1.0], 500),
                self.document("without", [0.0, 0.5], 1500),
            ]
        )
        self.assertIn("n = 2, single run", text)
        self.assertIn(
            "| With knowledge base | 2 | 0.750 | 0.750 | 0.750 | 1,000 | 20 | $1.0000 |",
            text,
        )
        self.assertIn(
            "| Without | 2 | 0.250 | 0.250 | 0.250 | 3,000 | 20 | $1.0000 |", text
        )
        self.assertIn("## Per case", text)
        self.assertIn("Pass: the knowledge base used 66.7% fewer input tokens", text)
        self.assertIn("agentgateway v1.6.0", text)

    def test_a_failing_pass_mark_is_reported(self):
        text = kb.build_report(
            [self.document("with", [0.2], 1500), self.document("without", [0.4], 1000)]
        )
        self.assertIn("Fail: ", text)
        self.assertNotIn("Pass:", text)

    def test_one_condition_alone_has_no_verdict(self):
        text = kb.build_report([self.document("with", [1.0])])
        self.assertIn("Only one condition was run", text)

    def test_two_model_ids_give_no_verdict(self):
        other = self.document("without", [0.4])
        other["runs"][0]["models"] = ["another-id"]
        text = kb.build_report([self.document("with", [0.5]), other])
        self.assertIn("different model IDs, so there is no verdict", text)
        self.assertNotIn("Pass:", text)

    def test_results_for_other_models_cases_or_limits_cannot_be_combined(self):
        for field, value in (("model", "n"), ("cases_sha256", "z"), ("timeout", 60)):
            other = dict(self.document("without", [0.0]), **{field: value})
            with self.assertRaises(kb.BacktestError, msg=field):
                kb.build_report([self.document("with", [0.0]), other])

    def test_a_missing_cost_is_shown_not_counted_as_zero(self):
        document = self.document("with", [1.0, 1.0])
        document["runs"][1].update(cost_usd=None, cost_note="no tokens recorded")
        text = kb.build_report([document, self.document("without", [0.0, 0.0])])
        self.assertIn("$0.5000+", text)
        self.assertIn("no tokens recorded", text)

    def test_the_report_has_a_questions_table_with_estimated_tokens(self):
        text = kb.build_report(
            [
                self.document("with", [0.5, 0.5], 500),
                self.document("without", [0.5, 0.5]),
            ]
        )
        self.assertIn("## Questions used", text)
        self.assertIn("answer characters divided by 4", text)
        self.assertIn("| kb_uses | 4 | 800 | 200 |", text)
        self.assertIn("| kb_touches | 2 | 82 | 20 |", text)
        self.assertIn("| kb_entry_points | 0 | 0 | 0 |", text)
        self.assertIn("| All | 6 | 882 | 220 |", text)

    def test_the_report_names_the_baseline_run_and_earlier_paid_runs(self):
        text = kb.build_report(
            [self.document("with", [0.5]), self.document("without", [0.5])],
            baseline_run="777",
            earlier_runs=["5", "9"],
        )
        self.assertIn("kept result of workflow run 777", text)
        self.assertIn("Earlier paid runs on these same cases", text)
        self.assertIn("5, 9", text)
        self.assertIn("AGENTS.md and CLAUDE.md", text)
        self.assertIn("both conditions alike", text)

    def test_the_report_lists_the_requirements(self):
        text = kb.build_report([self.document("with", [0.5, 0.5])])
        self.assertIn("## Requirements", text)
        self.assertIn("- #1: Fix thing 1", text)

    def test_report_mode_writes_results_and_report_files(self):
        with TemporaryDirectory() as tmp:
            for name, condition in (("a", "with"), ("b", "without")):
                (Path(tmp) / f"{name}.json").write_text(
                    json.dumps(
                        self.document(condition, [0.5], 500 if name == "a" else 900)
                    )
                )
            out = Path(tmp) / "out"
            options = kb.add_arguments(argparse.ArgumentParser()).parse_args(
                [
                    "--report",
                    f"{tmp}/a.json",
                    f"{tmp}/b.json",
                    "--out",
                    str(out),
                    "--baseline-run",
                    "42",
                ]
            )
            self.assertIn("n = 1, single run", kb.run(options))
            self.assertIn("workflow run 42", (out / "report.md").read_text())
            combined = json.loads((out / "results.json").read_text())
            self.assertEqual(combined["conditions"], ["with", "without"])

    def test_the_report_shows_the_build_tokens_and_cost(self):
        document = self.document("with", [1.0])
        document["build"] = {
            "input_tokens": 5000,
            "output_tokens": 700,
            "cost_usd": "0.25",
        }
        text = kb.build_report([document])
        self.assertIn("## Knowledge base build", text)
        self.assertIn("5,000 input, 700 output, estimated cost $0.2500", text)
        self.assertIn("not part of the totals or the pass mark", text)

    def test_the_build_usage_is_the_change_between_two_snapshots(self):
        with TemporaryDirectory() as tmp:
            before, after = Path(tmp) / "b.json", Path(tmp) / "a.json"
            before.write_text(json.dumps({"claude-test": [100, 10]}))
            after.write_text(json.dumps({"claude-test": [1100, 210]}))
            prices = BudgetTests().prices(tmp, "1000", "1000")
            build = kb.build_usage(before, after, prices)
            self.assertEqual(
                (build["input_tokens"], build["output_tokens"]), (1000, 200)
            )
            self.assertEqual(Decimal(build["cost_usd"]), Decimal("1.2"))


class CommandTests(unittest.TestCase):
    def test_the_module_runs_with_only_the_options_the_group_parser_names(self):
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
            kb.run(args)
        self.assertEqual(stop.exception.code, 2)

    def test_selection_is_not_part_of_the_shipped_command(self):
        with self.assertRaises(SystemExit) as stop:
            kb.run(argparse.Namespace(select=True))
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
            "--index",
            "--condition",
            "--max-cost",
            "--report",
            "--plan",
            "--check-baseline",
            "--write-key",
        ):
            self.assertIn(option, done.stdout)


class WorkflowTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/knowledge-backtest.yml").read_text()

    def code(self):
        return "\n".join(
            ln for ln in self.TEXT.splitlines() if not ln.lstrip().startswith("#")
        )

    def job(self, name):
        order = ["plan", "backtest", "report"]
        text = self.code().split(f"\n  {name}:\n")[1]
        if name != "report":
            text = text.split(f"\n  {order[order.index(name) + 1]}:\n")[0]
        return text

    def test_it_starts_only_by_hand_with_the_inputs(self):
        trigger = self.code().split("\npermissions:")[0]
        self.assertIn("workflow_dispatch:", trigger)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, trigger)
        for name, default in (
            ("model", "claude-haiku-4-5"),
            ("max_total_usd", "15"),
            ("cutoff", "46d3716f09850139544a80c5a809d28d825c5570"),
            ("baseline_run", ""),
        ):
            self.assertIn(f"      {name}:", trigger)
            self.assertRegex(trigger, rf"default: \"?{default}\"?\n")
        self.assertNotIn("max_cost", trigger)
        self.assertIn("40-character commit SHA", self.TEXT)

    def test_the_secret_is_named_once_in_the_first_step_and_masked(self):
        self.assertEqual(self.TEXT.count("secrets."), 1)
        first_step = self.job("backtest").split("- uses:")[0]
        self.assertIn("secrets.LIVE_ANTHROPIC_API_KEY", first_step)
        self.assertIn("::add-mask::", first_step)
        self.assertIn("chmod 600", first_step)
        self.assertIn("::notice", first_step)
        self.assertIn("GITHUB_STEP_SUMMARY", first_step)
        self.assertNotIn("secrets.", self.TEXT.split("\n  report:\n")[1])
        self.assertNotIn("secrets.", self.job("plan"))

    def test_nothing_unverified_is_used_and_the_pins_are_the_proven_ones(self):
        self.assertNotIn("download-artifact", self.TEXT)
        for action in self.TEXT.split("uses: ")[1:]:
            self.assertRegex(action, r"^[\w./-]+@[0-9a-f]{40} # v")
        self.assertIn("gh run download", self.TEXT)
        self.assertIn(
            "19883929aff7834d777af1618a811d4d1352a46c02df3ba11aad8cafc2faf93e",
            self.TEXT,
        )

    def test_the_run_gets_no_key_and_no_artifact_holds_one(self):
        for upload in self.TEXT.split("actions/upload-artifact")[1:]:
            self.assertNotIn("anthropic.key", upload.split("retention-days")[0])
        for step in ("Build the knowledge base", "Run the cases"):
            text = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertNotIn("secrets.", text)
            self.assertNotIn("KEY", text)
            self.assertNotIn("docker.sock", text)
            self.assertIn("/root/src:ro", text)
            self.assertIn("chmod 0700 /root", text)
        self.assertNotIn("--keep-privileges", self.TEXT)
        self.assertIn("--sandbox-users", self.TEXT)

    def test_the_target_repo_is_cloned_outside_the_workspace_with_full_blobs(self):
        job = self.job("backtest")
        self.assertIn("https://github.com/apache/dolphinscheduler", self.TEXT)
        clone = job.split("- name: Clone the target repo")[1].split("      - name:")[0]
        self.assertIn("$TARGET_DIR", clone)
        self.assertIn("TARGET_DIR=$RUNNER_TEMP/target", job)
        self.assertIn("--depth 3000", clone)
        self.assertNotIn("--filter", clone)
        self.assertNotIn("blob:none", self.TEXT)
        self.assertIn("/root/target:ro", job)
        self.assertNotIn("fetch-depth: 0", self.TEXT)
        self.assertNotIn(
            "GITHUB_TOKEN: ${{ github.token }}\n          CUTOFF", self.TEXT
        )
        # The cases are chosen from Git only.
        self.assertIn("select_backtest_cases", job)
        self.assertNotIn("pull-requests", self.TEXT)

    def test_git_is_told_the_runner_owned_clone_is_safe_before_the_build_fetch(self):
        build = (
            self.job("backtest")
            .split("- name: Build the knowledge base")[1]
            .split("      - name:")[0]
        )
        trust = 'git config --global --add safe.directory "*"'
        self.assertIn(trust, build)
        self.assertLess(build.index(trust), build.index(" fetch -q"))

    def test_the_plan_job_proves_the_index_options_before_any_paid_job(self):
        plan = self.job("plan")
        check = plan.split("- name: Check the CLI offers the index options")[1].split(
            "      - name:"
        )[0]
        for text in ("code --help", "knowledge build --help", "knowledge serve --help"):
            self.assertIn(text, check)
        self.assertIn("--knowledge", check)
        self.assertIn("--index", check)
        self.assertIn("exit 1", check)
        self.assertLess(
            plan.index("Check the CLI offers"), plan.index("Check the inputs and plan")
        )
        self.assertNotIn("secrets.", plan)
        # Both case jobs (with and without) wait for it.
        self.assertIn("needs: plan", self.job("backtest"))

    def test_the_kept_run_must_be_this_workflow_by_hand_on_this_commit_and_repo(self):
        fetch = (
            self.job("backtest")
            .split("- name: Fetch the kept run")[1]
            .split("      - name:")[0]
        )
        self.assertIn('actions/runs/$BASELINE_RUN"', fetch)
        for text in (
            "workflow_dispatch",
            '.head_sha)" = "$GITHUB_SHA"',
            "head_repository.full_name",
            ".github/workflows/knowledge-backtest.yml",
        ):
            self.assertIn(text, fetch)
        self.assertLess(fetch.index("actions/runs"), fetch.index("gh run download"))
        self.assertLess(fetch.index("gh run download"), fetch.index("--check-baseline"))

    def test_the_report_job_revalidates_the_baseline_run(self):
        report = self.job("report")
        self.assertIn("baseline_run is a run ID: digits only", report)
        self.assertLess(report.index("digits only"), report.index("gh run download"))

    def test_a_single_quoted_container_script_has_no_apostrophe_inside(self):
        import re

        bodies = re.findall(r"sh -euc '(.*?)\n\s*'\n", self.TEXT, re.DOTALL)
        self.assertEqual(len(bodies), 2)  # the build and the cases
        for body in bodies:
            self.assertNotIn("'", body)
        # The closing quote is the last line of each docker run command.
        for step in ("Build the knowledge base", "Run the cases"):
            run = self.TEXT.split(f"- name: {step}")[1].split("      - name:")[0]
            self.assertRegex(
                run, r"\n            '\n(?:\s*#.*\n)*\s*$|\n            '\n$"
            )

    def test_every_run_script_is_valid_shell(self):
        import re
        import tempfile

        text = "\n".join(
            ln for ln in self.TEXT.splitlines() if not ln.lstrip().startswith("#")
        )
        scripts = re.findall(
            r"\n        run: \|\n((?:          .*\n|\n)+)", text + "\n"
        )
        self.assertGreater(len(scripts), 10)
        for script in scripts:
            body = re.sub(r"\$\{\{.*?\}\}", "X", script)
            with tempfile.NamedTemporaryFile("w", suffix=".sh") as handle:
                handle.write(body)
                handle.flush()
                done = subprocess.run(
                    ["bash", "-n", handle.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            self.assertEqual(done.returncode, 0, done.stderr + "\n" + body[:200])

    def test_the_input_text_gives_the_current_build_reserve(self):
        self.assertIn("the build gets 0.50", self.TEXT)
        self.assertNotIn("the build gets 1 ", self.TEXT)

    def test_the_plan_summary_states_how_the_limit_works(self):
        plan = self.job("plan")
        for text in (
            "enforced before each case with a 25% margin over the dearest case",
            "a case cannot be stopped mid-run",
            "the unused build reserve is the remaining margin under",
        ):
            self.assertIn(text, plan)

    def test_the_build_gets_only_the_base_ancestry_and_cases_get_the_full_clone(self):
        build = (
            self.job("backtest")
            .split("- name: Build the knowledge base")[1]
            .split("      - name:")[0]
        )
        self.assertIn("matrix.condition == 'with'", build)
        self.assertIn("knowledge build --commit", build)
        self.assertIn("--index", build)
        self.assertIn("fetch -q --no-tags --update-shallow", build)
        self.assertNotIn("clone", build)  # the build user never gets later commits

    def test_two_conditions_run_in_parallel_each_with_its_own_preview(self):
        job = self.job("backtest")
        self.assertIn("matrix:", job)
        self.assertIn("fromJSON(needs.plan.outputs.conditions)", job)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", job)
        self.assertIn("grep -qi 'real provider'", job)
        self.assertIn("--condition", job)
        self.assertIn('--max-cost "$JOB_SHARE"', job)
        self.assertIn("--index", job)

    def test_the_models_outside_network_is_cut_and_proven_cut(self):
        text = self.TEXT
        self.assertIn(
            "iptables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        self.assertIn(
            "ip6tables -I OUTPUT -m owner --uid-owner 65534 ! -o lo -j REJECT", text
        )
        proof = text.split("- name: Prove the model has no outside network")[1].split(
            "      - name:"
        )[0]
        self.assertIn("--user 65534:65534", proof)
        self.assertIn("sys.exit", proof)
        self.assertIn("127.0.0.1", proof)
        for later in ("- name: Build the knowledge base", "- name: Run the cases"):
            self.assertLess(text.index("- name: Prove the model"), text.index(later))

    def test_the_without_run_is_kept_for_90_days_and_can_be_reused(self):
        job = self.job("backtest")
        self.assertIn(
            "retention-days: ${{ matrix.condition == 'without' && 90 || 30 }}", job
        )
        self.assertIn("baseline-key.json", job)
        self.assertIn("--write-key", job)
        self.assertIn("--check-baseline", job)
        self.assertIn("baseline_run", self.TEXT)
        fetch = job.split("- name: Fetch the kept run")[1].split("      - name:")[0]
        self.assertIn("gh run download", fetch)
        self.assertIn("BASELINE_RUN", fetch)
        self.assertIn("[!0-9]", self.TEXT)  # the run ID is digits only
        # The kept run is checked before the preview starts or anything is paid.
        self.assertLess(
            job.index("- name: Fetch the kept run"),
            job.index("- name: Start the Docker preview"),
        )
        self.assertIn("actions: read", job)
        plan = self.job("plan")
        self.assertIn("reuse", plan)

    def test_the_spending_limit_is_planned_before_the_first_paid_step(self):
        plan = self.job("plan")
        self.assertIn("--plan", plan)
        self.assertIn("GITHUB_STEP_SUMMARY", plan)
        self.assertIn("conditions=", plan)
        self.assertIn("job_share", plan)
        self.assertIn("needs: plan", self.job("backtest"))
        self.assertIn("--reserve", self.job("backtest"))
        self.assertNotIn("secrets.", plan)

    def test_permissions_are_per_job_and_the_top_has_no_extra(self):
        top = self.TEXT.split("\njobs:")[0]
        self.assertNotIn("actions: read", top)
        self.assertIn("permissions:\n  contents: read", top)

    def test_the_report_job_compares_the_cases_then_writes_log_summary_and_artifact(
        self,
    ):
        job = self.job("report")
        self.assertIn("needs: [plan, backtest]", job)
        self.assertIn("actions: read", job)
        self.assertIn("sha256sum", job)
        self.assertIn("chose different cases", job)
        self.assertIn("--report", job)
        self.assertIn("--build-usage", job)
        self.assertIn("--earlier-keys", job)
        self.assertIn("--baseline-run", job)
        self.assertIn("GITHUB_STEP_SUMMARY", job)

    def test_models_are_always_removed_before_the_preview_stops(self):
        body = self.job("backtest")
        self.assertLess(
            body.index("- name: Remove the models"),
            body.index("- name: Stop the disposable"),
        )
        step = body.split("- name: Remove the models")[1].split("- name:")[0]
        self.assertIn("always()", step)
        self.assertIn("--teardown", step)


if __name__ == "__main__":
    unittest.main()
