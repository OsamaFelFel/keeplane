"""The real task set's runner: scoring, token and cost records, a fake CLI."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from tests.real_tasks import run

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/real_tasks/fake_keeplane.py"


def starting_copy(task, into):
    work = Path(into) / "repo"
    shutil.copytree(task["dir"] / "repo", work)
    return work


class TaskDefinitionTests(unittest.TestCase):
    def test_there_are_four_to_six_tasks_with_prompt_and_hidden_tests(self):
        tasks = run.load_tasks()
        self.assertTrue(4 <= len(tasks) <= 6)
        for task in tasks:
            self.assertTrue(task["prompt"].strip(), task["id"])
            self.assertEqual(
                sorted(p.name for p in (task["dir"] / "scoring").iterdir()),
                ["hidden_tests.py"],
            )

    def test_the_model_never_sees_scoring_or_solutions(self):
        for task in run.load_tasks():
            names = {p.name for p in (task["dir"] / "repo").rglob("*") if p.is_file()}
            self.assertFalse(
                {n for n in names if n.startswith("test_") or "hidden" in n}, task["id"]
            )

    def test_each_start_fails_some_hidden_tests(self):
        for task in run.load_tasks():
            with tempfile.TemporaryDirectory() as scratch:
                passed, total = run.score(starting_copy(task, scratch), task)
            self.assertEqual(total, task["tests"], task["id"])
            self.assertLess(passed, total, task["id"])

    def test_each_reference_solution_passes_every_hidden_test(self):
        for task in run.load_tasks():
            with tempfile.TemporaryDirectory() as scratch:
                work = starting_copy(task, scratch)
                shutil.copytree(task["dir"] / "solution", work, dirs_exist_ok=True)
                self.assertEqual(
                    run.score(work, task), (task["tests"], task["tests"]), task["id"]
                )


class ParsingTests(unittest.TestCase):
    TABLE = (
        "Your usage for today, 10 December 2026, and this month, December 2026.\n\n"
        "Model              Period      Input tokens  Output tokens  Estimated cost\n"
        "claude-sonnet-5-5  Today              1,200            300  $0.0048\n"
        "                   This month     1,251,200        210,300  $4.57\n"
        "local-coder        Today                 10              5  —\n"
        "                   This month            10              5  —\n\n"
        "Costs are estimates from each provider's list price.\n"
    )

    def test_this_month_rows_are_read_per_model(self):
        self.assertEqual(
            run.parse_usage(self.TABLE),
            {"claude-sonnet-5-5": (1_251_200, 210_300), "local-coder": (10, 5)},
        )

    def test_nothing_used_yet_is_an_empty_reading(self):
        text = (
            "Your usage for today, 1 December 2026, and this month, December 2026."
            "\n\nYou haven't used any models this month."
        )
        self.assertEqual(run.parse_usage(text), {})

    def test_other_output_is_unreadable(self):
        for text in ("", "Error: not signed in", "Your usage for today, x\n\nodd"):
            with self.assertRaises(run.UsageUnavailable):
                run.parse_usage(text)

    def test_delta_counts_only_what_changed(self):
        before = {"a": (10, 5), "b": (1, 1)}
        after = {"a": (110, 25), "b": (1, 1), "c": (7, 3)}
        self.assertEqual(run.usage_delta(before, after), {"a": (100, 20), "c": (7, 3)})
        self.assertIsNone(run.usage_delta(None, after))
        self.assertIsNone(run.usage_delta({"a": (500, 5)}, {"a": (10, 5)}))


class PricesTests(unittest.TestCase):
    def test_cost_is_tokens_times_the_shipped_list_price(self):
        prices = run.Prices()
        rows = json.loads(run.PRICE_LIST.read_text())["prices"]
        row = next(r for r in rows if r["model"] == "claude-sonnet-5-5")
        expected = (
            Decimal(row["input_per_million"]) * 2_000_000
            + Decimal(row["output_per_million"]) * 500_000
        ) / 1_000_000
        self.assertEqual(prices.cost("claude-sonnet-5-5", 2_000_000, 500_000), expected)
        self.assertIsNone(prices.cost("no-such-model", 1, 1))


class EnvironmentTests(unittest.TestCase):
    def test_secret_like_names_never_reach_the_cli(self):
        env = {
            "PATH": "/bin",
            "HOME": "/h",
            "ANTHROPIC_API_KEY": "x" * 20,
            "OPENAI_API_KEY": "y" * 20,
            "LIVE_ANTHROPIC_API_KEY": "z" * 20,
            "GITHUB_TOKEN": "t" * 20,
            "KEEPLANE_RUNTIME_DIR": "/r",
        }
        self.assertEqual(
            run.clean_environment(env),
            {"PATH": "/bin", "HOME": "/h", "KEEPLANE_RUNTIME_DIR": "/r"},
        )

    def test_logs_drop_secret_values(self):
        env = {"OPENAI_API_KEY": "sk-secret-value-123"}
        self.assertEqual(run.scrub("a sk-secret-value-123 b", env), "a [redacted] b")

    def test_results_must_be_outside_the_repo(self):
        self.assertFalse(run.outside_repo(ROOT / "test-results/x"))
        self.assertFalse(run.outside_repo(ROOT))
        self.assertTrue(run.outside_repo(tempfile.gettempdir()))


class FakeKeeplaneRunTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.out = Path(self.scratch.name) / "out"
        self.state = Path(self.scratch.name) / "state.json"

    def execute(self, mode="solve", models="m-one,m-two", tasks=None, timeout="60"):
        arguments = [
            "--models",
            models,
            "--out",
            str(self.out),
            "--keeplane",
            f"{sys.executable} {FAKE}",
            "--timeout",
            timeout,
        ]
        if tasks:
            arguments += ["--tasks", tasks]
        environment = {
            "FAKE_KEEPLANE_STATE": str(self.state),
            "FAKE_KEEPLANE_MODE": mode,
        }
        with mock.patch.dict(os.environ, environment), mock.patch("builtins.print"):
            self.assertEqual(run.main(arguments), 0)
        return json.loads((self.out / "results.json").read_text())

    def test_every_model_and_task_is_recorded_with_tokens_cost_and_time(self):
        document = self.execute()
        tasks = run.load_tasks()
        self.assertEqual(len(document["runs"]), 2 * len(tasks))
        for record in document["runs"]:
            self.assertEqual(record["tests_passed"], record["tests_total"])
            self.assertEqual(record["exit_status"], 0)
            self.assertEqual(
                (record["input_tokens"], record["output_tokens"]), (1000, 200)
            )
            self.assertEqual(list(record["per_model"]), [record["model"]])
            self.assertGreater(record["seconds"], 0)
            # The fake's models have no list price, so no cost is claimed.
            self.assertIsNone(record["cost_usd"])
            self.assertEqual(record["cost_note"], "no list price")
        text = (self.out / "results.md").read_text()
        self.assertIn("| Task | Model | Tests passed |", text)
        self.assertIn("| fix-chunk-bug | m-one | 9/9 | 1,000 | 200 |", text)
        self.assertEqual(len(list((self.out / "logs").iterdir())), 2 * len(tasks))

    def test_a_priced_model_gets_a_cost_from_the_price_list(self):
        document = self.execute(models="claude-sonnet-5-5", tasks="fix-chunk-bug")
        record = document["runs"][0]
        # 1,000 input at $2 and 200 output at $10 per million tokens.
        self.assertEqual(Decimal(record["cost_usd"]), Decimal("0.004"))

    def test_a_model_that_changes_nothing_fails_the_hidden_tests(self):
        record = self.execute("nothing", "m", "fix-chunk-bug")["runs"][0]
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_the_model_cannot_change_the_scoring_tests(self):
        record = self.execute("tamper", "m", "roman-numerals")["runs"][0]
        self.assertEqual((record["tests_passed"], record["tests_total"]), (15, 15))
        record = self.execute("nothing", "m", "roman-numerals")["runs"][0]
        self.assertEqual(record["tests_passed"], 0)

    def test_a_failing_run_is_recorded_not_raised(self):
        record = self.execute("fail", "m", "leaderboard-top")["runs"][0]
        self.assertEqual(record["exit_status"], 3)
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_a_run_past_its_time_is_killed_and_recorded(self):
        with mock.patch.object(run, "GRACE", 0):
            record = self.execute("hang", "m", "fix-chunk-bug", timeout="1")["runs"][0]
        self.assertEqual(record["exit_status"], "timeout")

    def test_unreadable_usage_leaves_tokens_unknown_but_still_scores(self):
        record = self.execute("no-usage", "m", "fix-chunk-bug")["runs"][0]
        self.assertIsNone(record["input_tokens"])
        self.assertEqual(record["cost_note"], "tokens unavailable")
        self.assertEqual(record["tests_passed"], record["tests_total"])

    def test_an_output_folder_inside_the_repo_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(["--models", "m", "--out", str(ROOT / "test-results/real")])


class WorkflowTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/real-task-set.yml").read_text()

    def test_it_starts_only_by_hand(self):
        trigger = self.TEXT.split("jobs:")[0]
        self.assertIn("workflow_dispatch:", trigger)
        lines = [ln for ln in trigger.splitlines() if not ln.lstrip().startswith("#")]
        code = "\n".join(lines)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, code)

    def test_each_secret_is_mapped_once_and_masked(self):
        for name in ("LIVE_ANTHROPIC_API_KEY", "LIVE_OPENAI_API_KEY"):
            self.assertEqual(self.TEXT.count("secrets." + name), 1)
        first_step_end = self.TEXT.index("- uses: actions/checkout")
        self.assertIn("secrets.LIVE_OPENAI_API_KEY", self.TEXT[:first_step_end])
        self.assertIn("::add-mask::", self.TEXT[:first_step_end])
        self.assertIn("chmod 600", self.TEXT[:first_step_end])
        self.assertIn("::notice", self.TEXT[:first_step_end])

    def test_the_task_run_gets_no_key_and_the_upload_only_results(self):
        run_step = self.TEXT.split("- name: Run the tasks")[1].split("- name: Show")[0]
        self.assertNotIn("KEY", run_step)
        self.assertNotIn("secrets.", run_step)
        upload = self.TEXT.split("actions/upload-artifact")[1].split("retention")[0]
        self.assertNotIn("anthropic.key", upload)
        self.assertNotIn("openai.key", upload)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", self.TEXT)
        self.assertIn(
            "19883929aff7834d777af1618a811d4d1352a46c02df3ba11aad8cafc2faf93e",
            self.TEXT,
        )


if __name__ == "__main__":
    unittest.main()
