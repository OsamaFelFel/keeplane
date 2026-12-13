"""The real task set's runner (a thin caller of `keeplane benchmark run`), its setup and workflow.

The tasks, their scoring and the command are tested in test_benchmark.py. Here the
runner is driven with the fake `keeplane` (tests/real_tasks/fake_keeplane.py): no
key, no model, no network.
"""

import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from tests.real_tasks import live_setup, run

ROOT = Path(__file__).resolve().parents[2]
FAKE = ROOT / "tests/real_tasks/fake_keeplane.py"


class ParsingTests(unittest.TestCase):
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

    def test_results_must_be_outside_the_repo(self):
        self.assertFalse(run.outside_repo(ROOT / "test-results/x"))
        self.assertFalse(run.outside_repo(ROOT))
        self.assertTrue(run.outside_repo(tempfile.gettempdir()))

    def test_the_price_list_check_finds_a_listed_model(self):
        prices = run.Prices()
        self.assertTrue(prices.has("claude-sonnet-5-5"))
        self.assertTrue(prices.has("claude-sonnet-5-5", "anthropic"))
        self.assertFalse(prices.has("no-such-model"))


class FakeKeeplaneRunTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.out = Path(self.scratch.name) / "out"
        self.state = Path(self.scratch.name) / "state.json"

    def execute(self, mode="solve", models="claude-sonnet-5-5", tasks=None, timeout="60"):
        arguments = [
            "--models",
            models,
            "--out",
            str(self.out),
            "--keeplane",
            f"{sys.executable} {FAKE}",
            "--timeout",
            timeout,
            "--keep-privileges",
        ]
        if tasks:
            arguments += ["--tasks", tasks]
        environment = {
            "FAKE_KEEPLANE_STATE": str(self.state),
            "FAKE_KEEPLANE_MODE": mode,
        }
        with mock.patch.dict(os.environ, environment), mock.patch("builtins.print"):
            status = run.main(arguments)
        return status, json.loads((self.out / "results.json").read_text())

    def test_every_model_and_task_is_recorded_with_tokens_cost_and_time(self):
        status, document = self.execute(models="claude-sonnet-5-5,gpt-5-mini")
        self.assertEqual(status, 0)
        self.assertEqual(len(document["runs"]), 10)
        for record in document["runs"]:
            self.assertEqual(record["tests_passed"], record["tests_total"])
            self.assertEqual(record["exit_status"], 0)
            self.assertEqual((record["input_tokens"], record["output_tokens"]), (1000, 200))
            self.assertGreater(record["seconds"], 0)
            # 1,000 input at $2 and 200 output at $10 per million tokens.
            self.assertEqual(Decimal(record["cost_usd"]), Decimal("0.004"))
        text = (self.out / "results.md").read_text()
        self.assertIn("| Task | Model | Tests passed |", text)
        self.assertIn("| fix-chunk-bug | gpt-5-mini | 9/9 | 1,000 | 200 | $0.0040 |", text)
        self.assertEqual(len(list((self.out / "logs").iterdir())), 10)

    def test_a_model_that_changes_nothing_fails_the_hidden_tests(self):
        _, document = self.execute("nothing", tasks="fix-chunk-bug")
        record = document["runs"][0]
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_a_failing_run_is_recorded_not_raised(self):
        _, document = self.execute("fail", tasks="leaderboard-top")
        record = document["runs"][0]
        self.assertEqual(record["exit_status"], 3)
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_a_stopped_run_says_why_in_the_results(self):
        status, document = self.execute("tools-fail", tasks="fix-chunk-bug,roman-numerals")
        self.assertEqual(status, 0)
        self.assertIn("claude-sonnet-5-5", document["stopped"])
        self.assertIn("tool calls fail", (self.out / "results.md").read_text())

    def test_a_model_name_cannot_start_with_a_dash(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(["--models", "--help,gpt-5-mini", "--out", str(self.out)])

    def test_an_output_folder_inside_the_repo_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(["--models", "gpt-5-mini", "--out", str(ROOT / "test-results/real")])

    def test_the_command_gets_the_options_and_no_secret(self):
        options = mock.Mock(
            benchmark=["bench"], keeplane=["python", "cli.py"], out="/o", timeout=5,
            score_timeout=7, python="py", tasks="a", developer_home=Path("/h"),
            sandbox_users=True, keep_privileges=False, max_usd=None)
        command = run.benchmark_command(options, "m", Path("/o/r.json"))
        self.assertEqual(command[:5], ["bench", "benchmark", "run", "--model", "m"])
        for flag in ("--sandbox-users", "--tasks", "--developer-home", "--json", "--log-dir"):
            self.assertIn(flag, command)
        self.assertNotIn("--keep-privileges", command)


class LiveSetupTests(unittest.TestCase):
    def answer(self, returncode=0, stdout=""):
        return lambda argv: mock.Mock(returncode=returncode, stdout=stdout)

    def test_a_key_goes_only_to_https_or_this_machine(self):
        for good in (
            "https://keeplane.example",
            "http://127.0.0.1:3000",
            "http://localhost:3000",
        ):
            self.assertEqual(live_setup.check_server(good), good)
        for bad in (
            "http://keeplane.example",
            "http://127.0.0.1.evil.test",
            "ftp://x",
            "",
        ):
            with self.assertRaises(SystemExit):
                live_setup.check_server(bad)

    def test_only_an_empty_fixture_address_counts_as_real(self):
        self.assertTrue(live_setup.preview_is_real(self.answer(0, ""), "openai"))
        self.assertTrue(live_setup.preview_is_real(self.answer(0, "\n"), "anthropic"))
        for answer in (
            self.answer(0, "https://cloud-provider:18443/v1"),
            self.answer(1, ""),
        ):
            self.assertFalse(live_setup.preview_is_real(answer, "openai"))

        def broken(argv):
            raise OSError("no docker")

        self.assertFalse(live_setup.preview_is_real(broken, "openai"))

    def test_the_variable_checked_is_the_chosen_providers(self):
        seen = []
        live_setup.preview_is_real(
            lambda argv: seen.append(argv[-1]) or mock.Mock(returncode=0, stdout=""),
            "anthropic",
        )
        self.assertIn("PREVIEW_ANTHROPIC_BASE_URL", seen[0])

    def test_a_model_without_a_price_or_with_a_dash_is_refused_before_setup(self):
        live_setup.check_models(["gpt-5-mini", "claude-sonnet-5-5"])
        for bad in (["made-up-model"], ["-x"], ["gpt-5-mini", "--model"]):
            with self.assertRaises(SystemExit):
                live_setup.check_models(bad)

    def test_teardown_with_nothing_registered_is_clean_and_repeatable(self):
        with tempfile.TemporaryDirectory() as scratch:
            state = Path(scratch) / "state.json"
            self.assertTrue(live_setup.teardown(state))
            state.write_text('{"models": [], "users": []}')
            self.assertTrue(live_setup.teardown(state))


class WorkflowTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/real-task-set.yml").read_text()

    def test_it_starts_only_by_hand(self):
        trigger = self.TEXT.split("jobs:")[0]
        self.assertIn("workflow_dispatch:", trigger)
        lines = [ln for ln in trigger.splitlines() if not ln.lstrip().startswith("#")]
        code = "\n".join(lines)
        for event in ("pull_request", "push:", "schedule", "cron", "workflow_run"):
            self.assertNotIn(event, code)

    def test_job_level_env_does_not_use_the_runner_context(self):
        job_env = self.TEXT.split("    env:\n", 1)[1].split("    steps:")[0]
        self.assertNotIn("runner.", job_env)
        first_step = self.TEXT[: self.TEXT.index("- uses: actions/checkout")]
        for name in ("RESULTS", "DEVELOPER_HOME", "STATE_FILE"):
            self.assertIn(name + "=$RUNNER_TEMP/", first_step)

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
        self.assertIn("chmod 0700 /root", run_step)
        self.assertIn("stat -c %a /root", run_step)
        self.assertNotIn("docker.sock", self.TEXT)
        self.assertIn("/root/src:ro", run_step)
        self.assertIn("--developer-home", run_step)
        self.assertNotIn("--keep-privileges", self.TEXT)
        self.assertIn("KEEPLANE_REAL_PROVIDERS=1", self.TEXT)
        self.assertIn(
            "19883929aff7834d777af1618a811d4d1352a46c02df3ba11aad8cafc2faf93e",
            self.TEXT,
        )


if __name__ == "__main__":
    unittest.main()


class WorkflowCleanupTests(unittest.TestCase):
    TEXT = (ROOT / ".github/workflows/real-task-set.yml").read_text()

    def test_the_preview_must_say_it_is_in_real_provider_mode(self):
        start = self.TEXT.split("- name: Start the Docker preview")[1].split("- name:")[
            0
        ]
        self.assertIn("grep -qi 'real provider'", start)
        self.assertIn("exit 1", start)

    def test_the_models_and_developer_are_always_removed(self):
        step = self.TEXT.split("- name: Remove the models and the developer")[1]
        step = step.split("- name:")[0]
        self.assertIn("always()", step)
        self.assertIn("--teardown", step)
        # Before the preview is stopped, which would leave the key behind.
        self.assertLess(
            self.TEXT.index("- name: Remove the models"),
            self.TEXT.index("- name: Stop the disposable"),
        )
