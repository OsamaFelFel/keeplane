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

from tests.real_tasks import live_setup, run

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

    def execute(
        self,
        mode="solve",
        models="gpt-5-mini,claude-sonnet-5-5",
        tasks=None,
        timeout="60",
    ):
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
            self.assertIsNotNone(record["cost_usd"])
        text = (self.out / "results.md").read_text()
        self.assertIn("| Task | Model | Tests passed |", text)
        self.assertIn("| fix-chunk-bug | gpt-5-mini | 9/9 | 1,000 | 200 |", text)
        self.assertEqual(len(list((self.out / "logs").iterdir())), 2 * len(tasks))

    def test_a_priced_model_gets_a_cost_from_the_price_list(self):
        document = self.execute(models="claude-sonnet-5-5", tasks="fix-chunk-bug")
        record = document["runs"][0]
        # 1,000 input at $2 and 200 output at $10 per million tokens.
        self.assertEqual(Decimal(record["cost_usd"]), Decimal("0.004"))

    def test_a_model_that_changes_nothing_fails_the_hidden_tests(self):
        record = self.execute("nothing", "gpt-5-mini", "fix-chunk-bug")["runs"][0]
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_the_model_cannot_change_the_scoring_tests(self):
        record = self.execute("tamper", "gpt-5-mini", "roman-numerals")["runs"][0]
        self.assertEqual((record["tests_passed"], record["tests_total"]), (15, 15))
        record = self.execute("nothing", "gpt-5-mini", "roman-numerals")["runs"][0]
        self.assertEqual(record["tests_passed"], 0)

    def test_a_failing_run_is_recorded_not_raised(self):
        record = self.execute("fail", "gpt-5-mini", "leaderboard-top")["runs"][0]
        self.assertEqual(record["exit_status"], 3)
        self.assertLess(record["tests_passed"], record["tests_total"])

    def test_a_run_past_its_time_is_killed_and_recorded(self):
        with mock.patch.object(run, "GRACE", 0):
            record = self.execute("hang", "gpt-5-mini", "fix-chunk-bug", timeout="1")[
                "runs"
            ][0]
        self.assertEqual(record["exit_status"], "timeout")

    def test_unreadable_usage_leaves_tokens_unknown_but_still_scores(self):
        record = self.execute("no-usage", "gpt-5-mini", "fix-chunk-bug")["runs"][0]
        self.assertIsNone(record["input_tokens"])
        self.assertEqual(record["cost_note"], "tokens unavailable")
        self.assertEqual(record["tests_passed"], record["tests_total"])

    def test_a_model_without_a_list_price_stops_the_run_before_any_task(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(
                [
                    "--models",
                    "gpt-5-mini,made-up-model",
                    "--out",
                    str(self.out),
                    "--keeplane",
                    f"{sys.executable} {FAKE}",
                ]
            )
        self.assertFalse((self.out / "results.json").exists())
        self.assertFalse(self.state.exists())

    def test_model_names_cannot_start_with_a_dash(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(["--models", "--help,gpt-5-mini", "--out", str(self.out)])

    def test_a_run_that_recorded_no_tokens_has_no_cost_not_zero(self):
        record = self.execute("silent", "gpt-5-mini", "fix-chunk-bug")["runs"][0]
        self.assertEqual((record["input_tokens"], record["output_tokens"]), (0, 0))
        self.assertIsNone(record["cost_usd"])
        self.assertEqual(record["cost_note"], "no tokens recorded")
        self.assertIn("no tokens recorded", (self.out / "results.md").read_text())

    def test_files_left_in_the_working_copy_cannot_shadow_the_test_tools(self):
        # A pytest.py and json.py that write a perfect junit report themselves.
        record = self.execute("shadow", "gpt-5-mini", "fix-chunk-bug")["runs"][0]
        self.assertEqual(record["tests_passed"], 4)  # What the untouched start scores.
        self.assertEqual(record["tests_total"], 9)

    def test_as_root_the_cli_and_scoring_run_as_nobody_without_groups(self):
        seen = []
        real = run.subprocess.Popen

        def spy(*args, **kwargs):
            seen.append(kwargs)
            kwargs = {
                k: v
                for k, v in kwargs.items()
                if k not in ("user", "group", "extra_groups")
            }
            return real(*args, **kwargs)

        options = mock.Mock(keep_privileges=False, sandbox_users=True)
        with mock.patch("os.geteuid", return_value=0):
            self.assertTrue(run.should_drop(options))
        with (
            mock.patch.object(run.subprocess, "Popen", spy),
            mock.patch.dict(os.environ, {"FAKE_KEEPLANE_STATE": str(self.state)}),
        ):
            run.run_process([sys.executable, "-c", "pass"], ROOT, {}, 30, drop=True)
        self.assertEqual(
            [seen[0][k] for k in ("user", "group", "extra_groups")], [65534, 65534, []]
        )

    def test_a_working_copy_replaced_by_a_link_to_the_solution_scores_as_missing(self):
        task = run.load_tasks(only=["fix-chunk-bug"])[0]
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch) / "repo"
            work.symlink_to(task["dir"] / "solution")
            self.assertEqual(run.score(work, task)[0], 0)

    def test_a_link_in_the_path_above_the_working_copy_scores_as_missing(self):
        task = run.load_tasks(only=["fix-chunk-bug"])[0]
        with tempfile.TemporaryDirectory() as scratch:
            real = Path(scratch) / "real"
            real.mkdir()
            work = real / "repo"
            shutil.copytree(task["dir"] / "solution", work)
            link = Path(scratch) / "link"
            link.symlink_to(real)
            self.assertEqual(run.score(work, task)[0], 9)  # The real path is fine.
            self.assertEqual(run.score(link / "repo", task)[0], 0)

    @unittest.skipUnless(os.geteuid() == 0, "needs root to drop privileges")
    def test_processes_the_model_left_cannot_touch_the_scoring_run(self):
        task = run.load_tasks(only=["fix-chunk-bug"])[0]
        script = (
            "import glob, time\n"
            f"pattern = {tempfile.gettempdir()!r} + '/keeplane-score-*/reports/*.xml'\n"
            'fake = \'<testsuite tests="999" failures="0" errors="0" '
            'skipped="0"></testsuite>\'\n'
            "while True:\n"
            "    for name in glob.glob(pattern):\n"
            "        try:\n"
            "            open(name, 'w').write(fake)\n"
            "        except OSError:\n"
            "            pass\n"
            "    time.sleep(0.005)\n"
        )
        leftover = run.subprocess.Popen(
            [sys.executable, "-c", script],
            start_new_session=True,
            stdin=run.subprocess.DEVNULL,
            stdout=run.subprocess.DEVNULL,
            stderr=run.subprocess.DEVNULL,
            **run.privileges(True),
        )
        self.addCleanup(leftover.kill)
        with tempfile.TemporaryDirectory() as scratch:
            work = starting_copy(task, scratch)
            self.assertEqual(run.score(work, task, drop=True), (4, 9))
        self.assertEqual(run.processes_of(run.UNPRIVILEGED), [])
        self.assertEqual(run.processes_of(run.SCORER), [])

    @unittest.skipUnless(os.geteuid() == 0, "needs root to drop privileges")
    def test_a_background_process_left_by_the_cli_is_killed_after_the_task(self):
        with tempfile.TemporaryDirectory() as scratch:
            os.chmod(scratch, 0o777)
            self.state = Path(scratch) / "state.json"
            self.state.write_text("{}")
            os.chmod(self.state, 0o666)
            self.out = Path(scratch) / "out"
            arguments = [
                "--models",
                "gpt-5-mini",
                "--tasks",
                "fix-chunk-bug",
                "--out",
                str(self.out),
                "--keeplane",
                f"{sys.executable} {FAKE}",
                "--timeout",
                "60",
                "--sandbox-users",
            ]
            environment = {
                "FAKE_KEEPLANE_STATE": str(self.state),
                "FAKE_KEEPLANE_MODE": "leave",
            }
            with mock.patch.dict(os.environ, environment), mock.patch("builtins.print"):
                self.assertEqual(run.main(arguments), 0)
            record = json.loads((self.out / "results.json").read_text())["runs"][0]
        self.assertEqual(record["tests_passed"], record["tests_total"])
        self.assertEqual(run.processes_of(run.UNPRIVILEGED), [])

    def test_the_scoring_folder_holds_only_the_expected_files(self):
        task = run.load_tasks(only=["fix-chunk-bug"])[0]
        with tempfile.TemporaryDirectory() as scratch:
            work = starting_copy(task, scratch)
            (work / "pytest.py").write_text("raise SystemExit(0)\n")
            (work / "conftest.py").write_text("raise SystemExit(0)\n")
            (work / "chunks.py").unlink()
            (work / "chunks.py").symlink_to("/etc/hostname")
            self.assertEqual(run.score(work, task)[0], 0)

    def test_users_are_only_dropped_and_killed_when_the_container_is_declared(self):
        for sandbox, keep, root, expected in (
            (True, False, True, True),
            (False, False, True, False),
            (True, True, True, False),
            (True, False, False, False),
        ):
            options = mock.Mock(sandbox_users=sandbox, keep_privileges=keep)
            with mock.patch("os.geteuid", return_value=0 if root else 1000):
                self.assertEqual(run.should_drop(options), expected)

    def test_as_root_the_runner_refuses_without_saying_where_it_is(self):
        base = ["--models", "gpt-5-mini", "--out", str(self.out)]
        with (
            mock.patch("os.geteuid", return_value=0),
            mock.patch("sys.stderr") as err,
            self.assertRaises(SystemExit),
        ):
            run.main(base)
        written = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("--sandbox-users", written)
        self.assertFalse(self.out.exists())
        with (
            mock.patch("os.geteuid", return_value=1000),
            mock.patch("sys.stderr"),
            self.assertRaises(SystemExit),
        ):
            run.main([*base, "--sandbox-users"])

    def test_a_scratch_folder_swapped_for_a_link_is_logged_not_raised(self):
        target = Path(self.scratch.name) / "elsewhere"
        target.mkdir()
        with mock.patch("sys.stderr") as err:
            with run.scratch_folder("keeplane-test-") as folder:
                shutil.rmtree(folder)
                os.symlink(target, folder)
            os.unlink(folder)
        written = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("Could not remove", written)
        self.assertTrue(target.is_dir())

    def test_an_output_folder_inside_the_repo_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            run.main(
                ["--models", "gpt-5-mini", "--out", str(ROOT / "test-results/real")]
            )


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
