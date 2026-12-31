"""Real Git changes and workflow failure behavior for documentation selection."""

import json
import re
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCOPE = runpy.run_path(ROOT / ".github/scripts/ci_scope.py")
docs_only = SCOPE["docs_only"]
CHECKED_GUIDES = SCOPE["CHECKED_GUIDES"]


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.repo = Path(self.temporary.name)
        self.git("init", "--quiet")
        self.git("config", "user.email", "ci-fixture@example.invalid")
        self.git("config", "user.name", "CI fixture")
        self.git("config", "core.filemode", "true")
        for path in (
            "README.md",
            "components/cli/README.md",
            "docs/guide.md",
            "app.py",
        ):
            self.write(path)
        self.base = self.commit()

    def git(self, *arguments):
        return (
            subprocess.check_output(["git", *arguments], cwd=self.repo).decode().strip()
        )

    def write(self, path):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("updated documentation\n")
        target.chmod(0o644)

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", "fixture")
        return self.git("rev-parse", "HEAD")

    def selected(self, *, base=None, event_name="pull_request"):
        event = self.repo / "event.json"
        event.write_text(
            json.dumps(
                {
                    "pull_request": {
                        "base": {"sha": self.base if base is None else base},
                        "head": {"sha": self.git("rev-parse", "HEAD")},
                    }
                }
            )
        )
        return docs_only(event_name, event, directory=self.repo)

    def test_only_explicit_markdown_paths_skip(self):
        for path in ("README.md", "components/cli/README.md", "docs/guide.md"):
            (self.repo / path).write_text("human correction\n")
        self.write("docs/nested/new guide.md")
        self.commit()
        self.assertTrue(self.selected())

    def test_unknown_mixed_and_sensitive_paths_run_full(self):
        for path in (
            "app.py",
            "tests/cases.md",
            "licenses/notice.md",
            ".github/workflows/checks.yml",
            "docs/tool.py",
            "docs/data.json",
            "components/admin-ui/README.md",
            "unknown.md",
        ):
            with self.subTest(path=path):
                self.git("reset", "--hard", self.base)
                self.git("clean", "-fdq")
                self.write(path)
                (self.repo / path).write_text("changed application input\n")
                self.write("docs/also-added.md")
                self.commit()
                self.assertFalse(self.selected())

    def test_a_guide_checked_by_tests_runs_full(self):
        start = self.base
        for path in CHECKED_GUIDES:
            with self.subTest(path=path):
                self.git("reset", "--hard", start)
                self.git("clean", "-fdq")
                self.write(path)
                self.base = self.commit()
                (self.repo / path).write_text("new step\n")
                self.commit()
                self.assertFalse(self.selected())

    def test_every_guide_with_kubectl_commands_is_checked(self):
        with_kubectl = {"docs/guide/" + path.name
                        for path in (ROOT / "docs/guide").glob("*.md")
                        if "kubectl " in path.read_text()}
        self.assertLessEqual(with_kubectl, CHECKED_GUIDES)

    def test_doc_deletion_and_rename_run_full(self):
        (self.repo / "docs/guide.md").rename(self.repo / "docs/moved.md")
        self.commit()
        self.assertFalse(self.selected())
        self.git("reset", "--hard", self.base)
        (self.repo / "components/cli/README.md").unlink()
        self.commit()
        self.assertFalse(self.selected())

    def test_file_mode_or_symlink_change_runs_full(self):
        (self.repo / "README.md").chmod(0o755)
        self.commit()
        self.assertFalse(self.selected())
        self.git("reset", "--hard", self.base)
        target = self.repo / "docs/link.md"
        target.symlink_to("../app.py")
        self.commit()
        self.assertFalse(self.selected())

    def test_empty_missing_base_and_untrusted_sha_run_full(self):
        self.assertFalse(self.selected())
        self.write("docs/new.md")
        self.commit()
        for base in ("f" * 40, "0" * 40, "HEAD", "--output=oops", None):
            with self.subTest(base=base):
                if base is None:
                    self.assertFalse(docs_only("pull_request", self.repo / "absent"))
                else:
                    self.assertFalse(self.selected(base=base))

    def test_main_manual_and_initial_push_always_run_full(self):
        self.write("docs/new.md")
        self.commit()
        for name in ("push", "workflow_dispatch", "pull_request_target", None):
            with self.subTest(event=name):
                self.assertFalse(self.selected(event_name=name, base="0" * 40))

    def test_unreadable_malformed_or_incomplete_event_runs_full(self):
        path = self.repo / "event.json"
        for value in ("invalid", "[]", "{}", '{"pull_request":null}', "x" * 65537):
            with self.subTest(value=value[:30]):
                path.write_text(value)
                self.assertFalse(docs_only("pull_request", path))

    def test_nul_paths_do_not_become_shell_arguments(self):
        self.write("docs/quoted ' name\n$(touch oops).md")
        self.commit()
        self.assertTrue(self.selected())
        self.assertFalse((self.repo / "oops").exists())


class WorkflowTests(unittest.TestCase):
    def test_existing_jobs_run_on_classifier_failure_or_unknown_output(self):
        workflow = ROOT / ".github/workflows/checks.yml"
        text = workflow.read_text()
        gate = "if: ${{ !cancelled() && (needs.scope.result != 'success' || needs.scope.outputs.docs_only != 'true') }}"
        for job in (
            "frontend",
            "backend-tests",
            "component-manifest",
            "local-application",
            "postgres",
            "detection-image",
            "cli-sign-in",
            "sign-in-outage",
            "coding-runtime",
            "release-journey",
        ):
            self.assertIn("  " + job + ":\n    needs: scope\n    " + gate, text)
        # The backend check reports the shards' result under its own name.
        self.assertIn(
            "  backend:\n    needs: [scope, backend-tests]\n    " + gate, text
        )
        self.assertNotIn("paths-ignore:", text)
        self.assertNotIn("pull_request_target:", text)

    def test_listed_sign_in_and_runtime_files_must_report_cases(self):
        text = (ROOT / ".github/workflows/checks.yml").read_text()
        sign_in = text.split("\n  cli-sign-in:\n", 1)[1].split(
            "\n  coding-runtime:\n", 1
        )
        job, runtime = sign_in
        # One list of files: the container gets it, pytest runs it, and the
        # last step fails if a file on it reports no case.
        self.assertIn("      SIGN_IN_TESTS: >-\n", job)
        self.assertIn("            -e SIGN_IN_TESTS \\\n", job)
        self.assertIn("                $SIGN_IN_TESTS \\\n", job)
        self.assertIn('os.environ["SIGN_IN_TESTS"].split()', job)
        self.assertIn("sys.exit(1 if skipped or empty else 0)", job)
        listed = job.split("SIGN_IN_TESTS: >-\n", 1)[1].split("    steps:", 1)[0]
        for name in listed.split():
            self.assertTrue((ROOT / name).is_file(), name)
        # Every test each coding-runtime file defines must run.
        for name in ("test_cli_runtime.py", "test_cli_signed_in_coding_native.py"):
            self.assertEqual(runtime.split("\n  release-journey:\n")[0].count(name), 2, name)
        self.assertIn("sys.exit(1 if missing else 0)", runtime)

    def test_release_journey_runs_every_case_with_the_runtime(self):
        text = (ROOT / ".github/workflows/checks.yml").read_text()
        job = re.split(
            r"\n  [a-z-]+:\n    needs:", text.split("\n  release-journey:\n", 1)[1]
        )[0]
        # Task 009-15: both gateway modes, with the pinned runtime, and the
        # last check fails if a case was skipped or did not run.
        self.assertIn("tests/e2e/test_developer_journey_release.py -m live", job)
        self.assertIn("--collect-only", job)
        self.assertIn("-e KEEPLANE_OPENCODE_V2_BIN=/opt/runtime/opencode", job)
        self.assertIn("RUNTIME_BINARY_SHA256: aa31844e35bdf667", job)
        self.assertIn("--target postgres-cli-auth-trial", job)
        self.assertIn(
            "sys.exit(1 if expected - ran or skipped or not expected else 0)", job
        )

    def test_restart_and_outage_cases_fail_on_skip_or_a_missing_case(self):
        text = (ROOT / ".github/workflows/checks.yml").read_text()
        job = text.split("\n  sign-in-outage:\n", 1)[1].split("\n  coding-runtime:\n", 1)[0]
        suite = "tests/e2e/test_sign_in_restart_outage.py"
        self.assertTrue((ROOT / suite).is_file())
        # The same file is listed, run and checked: a skip or an unrun case fails.
        self.assertIn(suite + " -m live --collect-only -q", job)
        self.assertIn(suite + " -m live -rs --junitxml", job)
        self.assertIn("sys.exit(1 if expected - ran or skipped or not expected else 0)", job)
        self.assertIn(".read_text().splitlines()", job)
        self.assertNotIn(".read_text().split())", job)
        self.assertIn("--target postgres-cli-auth-trial -t keeplane-preview:postgres-cli-auth-local", job)


if __name__ == "__main__":
    unittest.main()
