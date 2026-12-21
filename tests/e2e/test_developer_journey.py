"""Spec 009: the developer half of the MVP journey on the default preview.

Runs DEV-01 to DEV-05 in order (task 009-13), then DEV-06 to DEV-08
(``later_cases``) and DEV-09 and DEV-10 on developers' own keys
(``own_key_cases``), against the Docker preview started by
``python3 deploy/local/up.py`` with no flags. A temporary developer signs in
from the source-tree CLI through the browser flow, lists and chooses a model in
a sample Git repo with a failing test, and runs ``keeplane code`` with the real
pinned OpenCode 2.0.27 runtime through the guarded gateway. The model is a
deterministic, tool-capable fixture an admin adds and approves as a local
model (``tests/fixtures/journey_coder.py``), so the runtime's read and edit
really happen. Before the task, the developer saves a temperature and a
maximum output for that model in their CLI settings file, and the fixture
checks they arrive unchanged (DEV-03b, Spec 004 ST26). DEV-04 adds the
preview's fixture cloud model on a shared key for the estimated cost. A second developer runs one task, and neither
developer's totals include the other's. Then the developer signs out and
nothing more is sent. DEV-09 and DEV-10 send tasks on developers' own keys
to the HTTPS fixture provider: a refused key stops the task, and an accepted
one answers it. Afterwards it removes what it created.

``run_cases`` takes the install to run on. By default it is the preview
(``PreviewInstall``); test_developer_journey_release.py runs DEV-01 to DEV-08
on release installs in both gateway modes (task 009-15).

The runtime comes from ``KEEPLANE_OPENCODE_V2_BIN`` (the hash-pinned binary the
``coding-runtime`` check downloads). Without it, DEV-03 and DEV-04 are recorded
as not run and the test is skipped, so CI fails. DEV-03b is also not run until
the CLI has ``request_settings.py`` (task 009-12). See
developer-journey-cases.md.
"""

import hashlib
import importlib.util
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import pytest

from components.cli import (
    browser_login,
    coding,
    device_login,
    project_identity,
    server_connection,
    settings_file,
    sign_in_again,
    usage,
)
from components.cli.keeplane import SWITCHED
from components.cli.sign_in_again import SIGNED_OUT
from tests.e2e import test_preview_sign_in_live as preview
from tests.e2e import test_project_classes_live as classes
from tests.fixtures.journey_coder import ANSWER, USAGE, JourneyCoder
from tests.support.client import BASE, RUNTIME, Browser
from tests.support.gateway import GATEWAY_SCRIPT, RESOURCE_PATH
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only]

REPORT = report_path("developer-journey.json")
CASES = (
    "DEV-01",
    "DEV-02",
    "DEV-03",
    "DEV-03b",
    "DEV-04",
    "DEV-05",
    "DEV-06",
    "DEV-07",
    "DEV-08",
    "DEV-09",
    "DEV-10",
)
# Spec 004 ST26: what the developer saves for the model reaches it unchanged.
REQUEST_SETTINGS = {"temperature": 0.37, "max_tokens": 777}
# The binary the ADR 007 trials recorded and the coding-runtime check pins.
RUNTIME_SHA256 = "a2dee30005064075c216fdcc3fcaba7071c81b39d00b4286206faa50e461b61d"
# A priced row in the shipped list, served by the preview's cloud fixture.
CLOUD_UPSTREAM = "gpt-5-mini"
# DEV-09 and DEV-10: another fixture-served name, as each upstream is added once.
OWN_KEY_UPSTREAM = "gpt-4.1-mini"
FAILING = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST_FILE = (
    "import unittest\n\nfrom calc import add\n\n\n"
    "class AddTest(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n\n"
    'if __name__ == "__main__":\n    unittest.main()\n'
)
TASK = "Make the failing test pass"


def runtime_binary():
    """The pinned runtime, or None when this machine doesn't have it."""
    given = os.environ.get("KEEPLANE_OPENCODE_V2_BIN")
    if not given or not Path(given).is_file():
        return None
    if hashlib.sha256(Path(given).read_bytes()).hexdigest() != RUNTIME_SHA256:
        raise RuntimeError("KEEPLANE_OPENCODE_V2_BIN is not the pinned 2.0.27 binary")
    return Path(given)


def sample_repo(directory, remote):
    """A new Git repo with one small Python file and its failing test."""
    directory.mkdir()
    git = ["git", "-C", str(directory), "-c", "init.defaultBranch=main"]
    identity = ["-c", "user.name=Journey", "-c", "user.email=journey@example.test"]
    subprocess.run([*git, "init", "-q"], check=True, timeout=30)
    subprocess.run([*git, "remote", "add", "origin", remote], check=True, timeout=30)
    (directory / "calc.py").write_text(FAILING)
    (directory / "test_calc.py").write_text(TEST_FILE)
    subprocess.run([*git, "add", "."], check=True, timeout=30)
    subprocess.run(
        [*git, *identity, "commit", "-q", "-m", "Sample"], check=True, timeout=30
    )
    return directory


def sample_tests_pass(directory):
    result = subprocess.run(
        [sys.executable, "test_calc.py"],
        cwd=directory,
        capture_output=True,
        timeout=60,
        check=False,
    )
    return result.returncode == 0


def changed_files(directory):
    result = subprocess.run(
        ["git", "-C", str(directory), "diff", "--name-only"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return result.stdout.split()


class Developer(preview.Cli):
    """A developer at their own machine: own home folder, CLI and runtime on PATH."""

    def __init__(self, home, username, password, runtime, server=BASE):
        home.mkdir()
        super().__init__(home, username, password, server)
        if runtime is not None:
            tools = home / "bin"
            tools.mkdir()
            (tools / "opencode").symlink_to(runtime)
            self.env["PATH"] = str(tools) + os.pathsep + self.env.get("PATH", "")

    def run(self, *arguments, cwd=None, timeout=300, stdin=None):
        result = subprocess.run(
            [sys.executable, str(preview.CLI), *arguments],
            env=self.env,
            cwd=cwd or self.home,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()

    def profile(self):
        return self.home / ".config/keeplane/account"

    def token(self):
        return preview.access_token(self.profile())


class PreviewInstall:
    """The default Docker preview (``deploy/local/up.py``): SQLite, one app copy.

    The journey reads an install only through these attributes and methods;
    tests/fixtures/release_journey.py has the same ones for the release
    installs (task 009-15).
    """

    name = "the default preview"
    base = BASE
    gateway = preview.GATEWAY
    runner_port = classes.RUNNER_PORT
    runner_address = classes.RUNNER_ADDRESS
    # A new random suffix for the models each run; a release install names
    # its models before its gateway starts.
    suffix = None
    # The preview's gateway sends the shared key Keeplane keeps.
    shared_cloud_key = True
    # The preview stays after the run, so the journey restores it.
    disposable = False

    def secret(self, name):
        return (RUNTIME / name).read_text().strip()

    def exec(self, service, *arguments, timeout=60):
        return classes.compose("exec", "-T", service, *arguments, timeout=timeout)

    def gateway_requests(self):
        """How many requests the guarded gateway's listener has logged, or None."""
        logs = classes.compose(
            "--profile",
            "runtime",
            "logs",
            "--no-color",
            "--no-log-prefix",
            "gateway",
            runtime=True,
            timeout=60,
        )
        if logs.returncode:
            return None
        return sum(
            "request" in line.split() and "listener=keeplane-runtime" in line.split()
            for line in logs.stdout.splitlines()
        )

    def settled(self, expected, timeout):
        return preview.wait_for_report(expected, timeout)


PREVIEW = PreviewInstall()


def cloud_payload(install, name, key):
    """DEV-04's priced cloud model, as the admin adds it on this install.

    Keeplane keeps a shared key only for a gateway it runs. A customer-run
    gateway holds its own provider key, so there Keeplane adds the model
    with no key (Spec 004, docs/guide/gateway-configuration.md).
    """
    payload = {
        "name": name,
        "model": CLOUD_UPSTREAM,
        "source": "openai",
        "key_choice": "none",
        "approved_classes": ["Public"],
    }
    if install.shared_cloud_key:
        payload.update(key_choice="shared", shared_key=key)
    return payload


def usage_rows(base, token):
    data, _ = usage.fetch(base, token, None)
    return data, {row["model"]: row for row in data["models"]}


def counts(row, period):
    return {name: row[period][name] for name in usage.COUNTS} if row else None


def project_entry(admin, name):
    status, listing, _ = admin.fetch("/api/projects?" + urlencode({"search": name}))
    if status != 200:
        return None
    return next((row for row in listing["projects"] if row["name"] == name), None)


def run_cases(install=PREVIEW, expected=CASES, report_file=REPORT):
    """Run the journey's cases on ``install``; ``expected`` names the cases."""
    binary = runtime_binary()
    suffix = install.suffix or uuid.uuid4().hex[:8]
    coder_model, coder_upstream = "journey-coder-" + suffix, "journey-up-" + suffix
    cloud_model = "journey-cloud-" + suffix
    own_model = "journey-own-" + suffix
    remote = f"https://git.example.test/journey/sample-{suffix}.git"
    project_name = f"journey/sample-{suffix}"
    project_id = project_identity.remote_project(remote).id
    password = install.secret("first-admin-password")
    cloud_key = install.secret("cloud-provider-key")
    names = {"first": "journey-dev-" + suffix, "second": "journey-second-" + suffix}
    secrets = {key: uuid.uuid4().hex + uuid.uuid4().hex for key in names}
    cases, failures = [], []
    state = {"users": [], "models": []}
    approved_before = []
    admin = Browser(install.base)

    def record(identifier, verdict, observed):
        cases.append({"id": identifier, "verdict": verdict, "observed": observed})

    def not_run(identifier):
        record(
            identifier,
            "not-run",
            {"reason": "KEEPLANE_OPENCODE_V2_BIN does not name the pinned runtime"},
        )

    with (
        tempfile.TemporaryDirectory(prefix="keeplane-journey-") as directory,
        JourneyCoder([coder_upstream], port=install.runner_port) as coder,
    ):
        root = Path(directory)
        first = Developer(
            root / "first", names["first"], secrets["first"], binary, install.base
        )
        second = Developer(
            root / "second", names["second"], secrets["second"], binary, install.base
        )
        repo = sample_repo(root / "first/sample", remote)
        clone = sample_repo(root / "second/sample", remote)
        try:
            assert admin.login("first-admin", password)[0] == 200
            _, listing, _ = admin.fetch("/api/models")
            approved_before = sorted(
                row["id"] for row in listing["models"] if row.get("approved")
            )
            if not install.settled(preview.settled(len(approved_before)), 300):
                raise RuntimeError("The model enroller did not settle before the cases")
            for key in ("first", "second"):
                status, user, _ = admin.fetch(
                    "/api/users",
                    {
                        "username": names[key],
                        "role": "developer",
                        "password": secrets[key],
                    },
                    method="POST",
                )
                if status != 201:
                    raise RuntimeError(f"Creating a developer returned {status}")
                state["users"].append(user["id"])
            # The admin adds and approves the models, as in Models and routing:
            # the coder and the cloud model, and for DEV-09 and DEV-10 a cloud
            # model on developers' own keys.
            added = (
                {
                    "name": coder_model,
                    "model": coder_upstream,
                    "source": "runner",
                    "address": install.runner_address,
                    "approved_classes": ["Public"],
                },
                cloud_payload(install, cloud_model, cloud_key),
                {
                    "name": own_model,
                    "model": OWN_KEY_UPSTREAM,
                    "source": "openai",
                    "key_choice": "personal",
                    "approved_classes": ["Public"],
                },
            )
            for payload in added[: 3 if "DEV-09" in expected else 2]:
                status, result, _ = admin.fetch("/api/models", payload, method="POST")
                if status != 200:
                    raise RuntimeError(
                        f"Adding {payload['name']} returned {status}: {result}"
                    )
                state["models"].append(payload["name"])
            if not install.settled(
                preview.settled(len(approved_before) + len(state["models"])), 120
            ):
                raise RuntimeError("The model enroller did not enroll the new models")
            _, listing, _ = admin.fetch("/api/models")
            approved = {row["id"] for row in listing["models"] if row.get("approved")}
            unapproved = {
                row["id"] for row in listing["models"] if not row.get("approved")
            }

            # DEV-01: browser sign-in with the CLI's defaults, then whoami.
            code, out, err = first.run(
                "login", "--server", install.base, "--timeout", "60"
            )
            who = first.run("whoami")
            record(
                "DEV-01",
                "pass"
                if code == 0
                and out.endswith("Signed in to Keeplane.")
                and who[0] == 0
                and names["first"] in who[1]
                else "fail",
                {
                    "login_exit": code,
                    "login_output": out.splitlines()[-1:],
                    "login_errors": bool(err),
                    "whoami_exit": who[0],
                    "whoami_output": who[1],
                },
            )

            # DEV-02: in the sample repo, list the models and choose the coder.
            listed = first.run("models", cwd=repo)
            # Output that isn't the documented catalog is a recorded failure.
            try:
                catalog = json.loads(listed[1])
                shown = {row["id"] for row in catalog["models"]}
            except (ValueError, KeyError, TypeError):
                catalog, shown = None, set()
            if not isinstance(catalog, dict):
                catalog = None
            chosen = first.run("use", coder_model, cwd=repo)
            record(
                "DEV-02",
                "pass"
                if listed[0] == 0
                and catalog is not None
                and catalog.get("project_id") == project_id
                and {coder_model, cloud_model} <= shown
                and shown <= approved
                and not shown & unapproved
                and chosen[0] == 0
                and chosen[1] == SWITCHED.format(model=coder_model)
                else "fail",
                {
                    "models_exit": listed[0],
                    "listed": sorted(shown),
                    "all_listed_approved": shown <= approved,
                    "unapproved_listed": sorted(shown & unapproved),
                    "unapproved_in_admin_list": len(unapproved),
                    "models_output_is_catalog": catalog is not None,
                    "project_matches_repo": catalog is not None
                    and catalog.get("project_id") == project_id,
                    "use_exit": chosen[0],
                    "use_output": chosen[1],
                },
            )

            # DEV-03: one coding task with the real runtime through the gateway.
            first_turns = []
            # DEV-03b: the developer's request settings for the model, in the
            # "models" section of their own settings file, before the task.
            with patch.dict(
                os.environ,
                {
                    "HOME": str(first.home),
                    "XDG_CONFIG_HOME": str(first.home / ".config"),
                },
            ):
                settings_file.set_request_settings(coder_model, REQUEST_SETTINGS)
                saved = settings_file.request_settings(coder_model)
            if binary is None:
                not_run("DEV-03")
            else:
                failing_before = not sample_tests_pass(repo)
                coder.target = repo / "calc.py"
                before = coder.served()
                received_before = len(coder.received)
                code, out, err = first.run("code", TASK, cwd=repo)
                answers = coder.served() - before
                received = coder.received[received_before:]
                # Nothing of Keeplane's reaches the model: not the developer's
                # sign-in, the project or the gateway's markers.
                leaked = sorted(
                    {name for row in coder.forwarded[received_before:] for name in row}
                )
                first_turns.append(answers)
                entry = project_entry(admin, project_name)
                users = [row["username"] for row in (entry or {}).get("users", [])]
                record(
                    "DEV-03",
                    "pass"
                    if failing_before
                    and code == 0
                    and answers >= 3
                    and coder.tools == ["read", "edit"]
                    and (repo / "calc.py").read_text() == FIXED
                    and changed_files(repo) == ["calc.py"]
                    and sample_tests_pass(repo)
                    and ANSWER in out
                    and '"edit"' in out
                    and "calc.py" in out
                    and coding.USING_SWITCH.format(model=coder_model) in err
                    and coding.ANSWERED_BY.format(models=coder_model) in err
                    and entry is not None
                    and entry["id"] == project_id
                    and entry["initialized"] is False
                    and users == [names["first"]]
                    and not leaked
                    else "fail",
                    {
                        "test_failed_before": failing_before,
                        "code_exit": code,
                        "model_answers": answers,
                        "tool_calls": list(coder.tools),
                        "changed_files": changed_files(repo),
                        "test_passes_after": sample_tests_pass(repo),
                        "answer_shown": ANSWER in out,
                        "edit_shown": '"edit"' in out and "calc.py" in out,
                        "cli_messages": err.splitlines(),
                        "project": entry,
                        "runtime_errors": out.splitlines()[-3:] if code else [],
                        "keeplane_headers_at_model": leaked,
                    },
                )

            if binary is None:
                not_run("DEV-03b")
            elif importlib.util.find_spec("components.cli.request_settings") is None:
                # Task 009-12 (keeplane #257) gives the settings to the runtime.
                record(
                    "DEV-03b",
                    "not-run",
                    {
                        "reason": "needs components/cli/request_settings.py (task 009-12)"
                    },
                )
            else:
                sent = [
                    {name: row[name] for name in REQUEST_SETTINGS} for row in received
                ]
                record(
                    "DEV-03b",
                    "pass"
                    if saved == REQUEST_SETTINGS
                    and code == 0
                    and len(received) == answers >= 3
                    and all(row == REQUEST_SETTINGS for row in sent)
                    else "fail",
                    {
                        "saved": saved,
                        "code_exit": code,
                        "model_requests": len(received),
                        "received": received,
                    },
                )

            # DEV-04: a second developer works first; then the first developer
            # uses the cloud model and reads their own usage.
            if binary is None:
                not_run("DEV-04")
            else:
                code, _, _ = second.run(
                    "login", "--server", install.base, "--timeout", "60"
                )
                if code:
                    raise RuntimeError("The second developer could not sign in")
                coder.target = clone / "calc.py"
                before = coder.served()
                second_task = second.run(
                    "code", "--model", coder_model, TASK, cwd=clone
                )
                second_answers = coder.served() - before
                cloud_task = first.run(
                    "code", "--model", cloud_model, "Say hello", cwd=repo
                )
                shown = first.run("usage", cwd=repo)
                data, mine = usage_rows(install.base, first.token())
                _, theirs = usage_rows(install.base, second.token())

                def tokens(answers, per):
                    return {
                        "input_tokens": per[0] * answers,
                        "cache_write_tokens": 0,
                        "cache_read_tokens": 0,
                        "output_tokens": per[1] * answers,
                        "requests": answers,
                        "requests_without_usage": 0,
                        "requests_without_kinds": 0,
                        "requests_cache_unreported": answers,
                    }

                own_coder = tokens(
                    sum(first_turns),
                    (USAGE["prompt_tokens"], USAGE["completion_tokens"]),
                )
                cloud_row = mine.get(cloud_model)
                cloud_requests = (counts(cloud_row, "today") or {}).get("requests", 0)
                own_cloud = tokens(cloud_requests, (2, 3))
                periods = ("today", "this_month")
                lines = shown[1].splitlines()
                # The two lines under the table: what the Estimate rests on and what
                # Confirmed is (Spec 020).
                label = usage.cost_figures.price_line(
                    [usage.long_date(data["price_list"]["date"])]
                    if data["price_list"]
                    else []
                )

                def table_rows(model):
                    rows = [line.split() for line in lines]
                    start = next(
                        (
                            i
                            for i, row in enumerate(rows)
                            if row[:2] == [model, "Today"]
                        ),
                        None,
                    )
                    return [] if start is None else rows[start : start + 2]

                coder_lines, cloud_lines = (
                    table_rows(coder_model),
                    table_rows(cloud_model),
                )
                record(
                    "DEV-04",
                    "pass"
                    if second_task[0] == 0
                    and second_answers >= 3
                    and (clone / "calc.py").read_text() == FIXED
                    and cloud_task[0] == 0
                    and "mock cloud answer" in cloud_task[1]
                    and coding.ANSWERED_BY.format(models=cloud_model) in cloud_task[2]
                    and set(mine) == {coder_model, cloud_model}
                    and all(counts(mine[coder_model], p) == own_coder for p in periods)
                    and cloud_requests >= 1
                    and all(counts(cloud_row, p) == own_cloud for p in periods)
                    and mine[coder_model]["cost_status"] == "local"
                    and cloud_row["cost_status"] == "estimate"
                    # A new model name is priced from its first hour (ADR
                    # 029), so every token counts and the CLI adds no note.
                    and all(
                        Decimal(cloud_row[p]["estimated_cost"]) > 0
                        and not cloud_row[p]["cost_partial"]
                        for p in periods
                    )
                    and usage.PARTIAL_COST.format(model=cloud_model) not in shown[1]
                    and counts(theirs.get(coder_model), "today")
                    == tokens(
                        second_answers,
                        (USAGE["prompt_tokens"], USAGE["completion_tokens"]),
                    )
                    and cloud_model not in theirs
                    and shown[0] == 0
                    and len(coder_lines) == 2
                    and all(row[-2:] == [usage.LOCAL_COST] * 2 for row in coder_lines)
                    and coder_lines[0][2:4]
                    == [
                        format(own_coder["input_tokens"], ","),
                        format(own_coder["output_tokens"], ","),
                    ]
                    and len(cloud_lines) == 2
                    # Estimate is a dollar figure; Confirmed is "not confirmed" or a
                    # dollar figure (the mock answer states no charge).
                    and all(
                        (row[-3].startswith("$") and row[-2:] == ["not", "confirmed"])
                        or row[-2].startswith("$")
                        for row in cloud_lines
                    )
                    and label in shown[1]
                    else "fail",
                    {
                        "second_task_exit": second_task[0],
                        "second_answers": second_answers,
                        "second_usage_today": counts(theirs.get(coder_model), "today"),
                        "cloud_task_exit": cloud_task[0],
                        "cloud_messages": cloud_task[2].splitlines(),
                        "first_answers": first_turns,
                        "expected_coder": own_coder,
                        "coder_usage": {
                            p: counts(mine.get(coder_model), p) for p in periods
                        },
                        "cloud_usage": {p: counts(cloud_row, p) for p in periods},
                        "cost_status": {
                            model: row["cost_status"] for model, row in mine.items()
                        },
                        "cloud_cost": {
                            p: (cloud_row or {}).get(p, {}).get("estimated_cost")
                            for p in periods
                        },
                        "cloud_cost_partial": {
                            p: (cloud_row or {}).get(p, {}).get("cost_partial")
                            for p in periods
                        },
                        "usage_exit": shown[0],
                        "usage_output": lines,
                    },
                )

            # DEV-05: sign out, then try to code and list models: nothing
            # reaches the model or the guarded gateway. Then the old grant,
            # sent straight to the gateway, is refused (task 009-05).
            token = first.token()
            out = first.run("logout")
            before = coder.served()
            seen_before = install.gateway_requests()
            attempt = first.run("code", "anything", cwd=repo)
            listed = first.run("models", cwd=repo)
            time.sleep(2)  # Let the gateway write any request it received.
            seen_after = install.gateway_requests()
            replay = preview.guarded(token, project_id, coder_model, install.gateway)
            deadline = time.monotonic() + 15
            seen_probe = install.gateway_requests()
            while seen_probe == seen_after and time.monotonic() < deadline:
                time.sleep(1)
                seen_probe = install.gateway_requests()
            record(
                "DEV-05",
                "pass"
                if out[0] == 0
                and attempt[0] == 1
                and attempt[1] == ""
                and attempt[2] == SIGNED_OUT
                and listed[0] == 1
                and listed[1] == ""
                and listed[2] == SIGNED_OUT
                and coder.served() == before
                and seen_before is not None
                and seen_after == seen_before
                and replay[0] in (401, 403)
                and seen_probe == seen_after + 1
                else "fail",
                {
                    "logout_exit": out[0],
                    "logout_output": out[1],
                    "code_exit": attempt[0],
                    "code_output": attempt[1],
                    "code_message": attempt[2],
                    "models_exit": listed[0],
                    "models_message": listed[2],
                    "model_answers_after": coder.served() - before,
                    "gateway_requests_after_cli": None
                    if seen_before is None
                    else seen_after - seen_before,
                    "old_grant_at_gateway": replay[0],
                    "gateway_requests_after_probe": None
                    if seen_after is None
                    else seen_probe - seen_after,
                },
            )
            context = {
                "install": install,
                "first": first,
                "second": second,
                "clone": clone,
                "own_model": own_model,
                "cloud_key": cloud_key,
                "coder": coder,
                "repo": repo,
                "root": root,
                "remote": remote,
                "binary": binary,
                "password": password,
                "names": names,
                "coder_model": coder_model,
                "project_name": project_name,
                "project_id": project_id,
                "admin": admin,
                "failures": failures,
            }
            later_cases(record, context)
            if "DEV-09" in expected:
                own_key_cases(record, context)
        finally:
            for developer in (first, second):
                signed_in = (developer.profile() / "credential.json").exists()
                if signed_in and developer.run("logout")[0]:
                    failures.append(f"{developer.username} logout failed")
            restore(install, password, state, failures)
            # A disposable install is removed after the run, enroller and all.
            if (
                state["models"]
                and not install.disposable
                and not install.settled(preview.settled(len(approved_before)), 300)
            ):
                failures.append("the model enroller did not settle after clean-up")
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": f"Spec 009 developer journey {expected[0]} to {expected[-1]} on "
        + install.name,
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "runtime": "OpenCode 2.0.27 (pinned)" if binary else None,
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
        "not_run": [case["id"] for case in cases if case["verdict"] == "not-run"],
    }
    report_file.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{report['passed']} passed, {report['failed']} failed; "
        f"cleanup {cleanup}; {report_file}"
    )
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return report


# DEV-06 to DEV-08 (task 009 "Developer journey cases"), after the MVP journey.
def device_prefix(base):
    return "Open " + base + "/oauth/confirm-device/ and enter code "


# Ages one account's CLI access tokens past their end, as the clock would.
EXPIRE_SCRIPT = """
from datetime import timedelta
from django.utils import timezone
from oauth2_provider.models import AccessToken
print(AccessToken.objects.filter(user__username={username!r}).update(
    expires=timezone.now() - timedelta(seconds=1)))
"""
# The fixture serves HTTPS with the preview's test certificate (up.py).
CALLS_SCRIPT = (
    "import ssl, urllib.request; print(urllib.request.urlopen("
    "'https://cloud-provider:18443/calls', timeout=10, context="
    "ssl.create_default_context(cafile='/run/tls/ca.pem')).read().decode())"
)
# Marks one developer key, by its SHA-256 only, as the fixture provider
# accepting or refusing it, as a real provider would after issuing or revoking it.
MARK_KEY_SCRIPT = """
import json, sys
from pathlib import Path
path = Path("/tmp/own-keys.json")
try:
    marked = json.loads(path.read_text())
except (OSError, ValueError):
    marked = {}
marked[sys.argv[1]] = sys.argv[2]
path.write_text(json.dumps(marked))
print("marked")
"""


def approve(developer, code):
    """Approve a device code from another browser, as the developer."""
    try:
        return developer.approve_device(code)
    except (AssertionError, OSError, KeyError, ValueError):
        return False


def device_code(text, base=BASE):
    found = re.search(re.escape(device_prefix(base)) + r"(\S+)\.", text)
    return found.group(1) if found else None


def no_browser_login(developer):
    """`keeplane login` over SSH, approved from another browser.

    The fixture browser stays set in ``BROWSER``: over SSH the CLI must not
    use it (ADR 028), so only the device code can sign it in.
    """
    env = dict(developer.env, SSH_CONNECTION="203.0.113.7 50022 127.0.0.1 22")
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    process = subprocess.Popen(
        [sys.executable, str(preview.CLI), "login", "--timeout", "60"],
        env=env,
        cwd=developer.home,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        lines = [process.stdout.readline().strip() for _ in range(2)]
        code = device_code(lines[1], developer.server)
        approved = code is not None and approve(developer, code)
        out, err = process.communicate(timeout=90)
        return process.returncode, lines, approved, out.strip(), err.strip()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def in_terminal(developer, arguments, cwd, replies, timeout=180):
    """Run the CLI on a terminal, answering each prompt in ``replies`` in order.

    A device code shown on the way is approved from another browser. Returns
    the exit code, what the terminal showed, and whether a code was approved.
    """
    master, slave = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, str(preview.CLI), *arguments],
        env=developer.env,
        cwd=cwd,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    shown, seen, replies, approved = "", 0, list(replies), None
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.5)
            if not ready:
                if process.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:  # The terminal closes when the CLI exits.
                break
            if not chunk:
                break
            shown += chunk.decode(errors="replace").replace("\r\n", "\n")
            code = device_code(shown, developer.server)
            if code and approved is None:
                approved = approve(developer, code)
            while replies and replies[0][0] in shown[seen:]:
                prompt, reply = replies.pop(0)
                seen = shown.index(prompt, seen) + len(prompt)
                os.write(master, reply.encode())
        returncode = process.wait(timeout=10)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        os.close(master)
    return returncode, shown, approved


def expire_sign_in(install, username):
    """Expire the account's CLI sign-in on the server; how many were expired."""
    result = install.exec(
        "app",
        "python",
        "manage.py",
        "shell",
        "-c",
        EXPIRE_SCRIPT.format(username=username),
        timeout=60,
    )
    lines = result.stdout.split()
    return int(lines[-1]) if not result.returncode and lines else None


def cloud_state(install):
    """The cloud-provider fixture's record: answers, and key hashes it was sent."""
    result = install.exec("cloud-provider", "python", "-c", CALLS_SCRIPT, timeout=60)
    try:
        data = json.loads(result.stdout) if not result.returncode else None
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
        return None
    return data, result.stdout


def cloud_calls(install):
    """How many requests the cloud-provider fixture answered, or None."""
    state = cloud_state(install)
    try:
        return state[0]["count"] if state else None
    except (KeyError, TypeError):
        return None


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


def mark_key(install, key, verdict):
    """Tell the fixture provider to accept or refuse a key; only its hash is sent."""
    result = install.exec(
        "cloud-provider",
        "python",
        "-c",
        MARK_KEY_SCRIPT,
        key_hash(key),
        verdict,
        timeout=60,
    )
    if result.returncode or result.stdout.strip() != "marked":
        raise RuntimeError("Could not set the fixture provider's answer for a key")


def key_calls(state, key):
    """Accepted and refused requests the fixture saw with this key, by its hash."""
    seen = (state or {}).get("keys", {}).get(key_hash(key), {})
    return seen.get("accepted", 0), seen.get("refused", 0)


def key_list_status(developer, cwd, model):
    """`keeplane keys list` in the repo: its exit and the model's key status."""
    code, out, _ = developer.run("keys", "list", cwd=cwd)
    try:
        rows = json.loads(out)["models"]
        row = next(row for row in rows if row["id"] == model)
        return code, row["own_key_required"], row["status"]
    except (ValueError, KeyError, TypeError, StopIteration):
        return code, None, None


# Where the pinned runtime would keep a provider sign-in of its own (a
# subscription login); DEV-10 checks the developer has none.
RUNTIME_SIGN_INS = (".local/share/opencode/auth.json", ".config/opencode/auth.json")


def sign_in_client(developer):
    """Which sign-in client the developer's saved sign-in came from, or None."""
    try:
        saved = json.loads((developer.profile() / "credential.json").read_text())
    except (OSError, ValueError):
        return None
    return saved.get("client_id") if isinstance(saved, dict) else None


def sent_counts(coder, install):
    return coder.served(), install.gateway_requests(), cloud_calls(install)


def later_cases(record, context):
    """DEV-06 to DEV-08 after DEV-05, with the same preview, models and repo.

    DEV-06: the signed-out developer signs in over SSH with the device code.
    DEV-07: their sign-in is expired on the server; `code` in a script and in
    a terminal sends nothing, and the terminal offers to sign in again.
    DEV-08: the first admin signs in from the CLI and does DEV-02 and DEV-03.
    """
    first, coder, repo = context["first"], context["coder"], context["repo"]
    coder_model, names = context["coder_model"], context["names"]
    install = context["install"]

    # DEV-06: no browser can open here (SSH), so the device code signs in.
    code, lines, approved, out, err = no_browser_login(first)
    who = first.run("whoami")
    record(
        "DEV-06",
        "pass"
        if code == 0
        and lines[0] == browser_login.NO_BROWSER
        and device_code(lines[1], install.base) is not None
        and approved
        and out == "Signed in to Keeplane."
        and who[0] == 0
        and names["first"] in who[1]
        and sign_in_client(first) == device_login.CLIENT_ID
        else "fail",
        {
            "login_exit": code,
            "first_line": lines[0],
            "code_shown": device_code(lines[1], install.base) is not None,
            "approved_elsewhere": approved,
            "login_output": out,
            "login_errors": bool(err),
            "sign_in_client": sign_in_client(first),
            "whoami_exit": who[0],
            "whoami_output": who[1],
        },
    )

    # DEV-07: the server ends the sign-in; `code` sends nothing, in a script
    # and in a terminal, where it offers to sign in again.
    expired = expire_sign_in(install, names["first"])
    before = sent_counts(coder, install)
    script = first.run("code", "anything", cwd=repo)
    terminal = in_terminal(
        first,
        ["code", "anything"],
        repo,
        [
            (server_connection.EXPIRED + " " + sign_in_again.OFFER, "y\n"),
            (sign_in_again.START, "n\n"),
        ],
    )
    time.sleep(2)  # Let the gateway write any request it received.
    after = sent_counts(coder, install)
    who = first.run("whoami")
    record(
        "DEV-07",
        "pass"
        if expired
        and script[0] == 1
        and script[1] == ""
        and script[2]
        == server_connection.EXPIRED + " " + server_connection.SIGN_IN_AGAIN
        and terminal[0] == 1
        and server_connection.EXPIRED + " " + sign_in_again.OFFER in terminal[1]
        and terminal[2]
        and sign_in_again.START in terminal[1]
        and sign_in_again.NOT_STARTED in terminal[1]
        and None not in before
        and after == before
        and who[0] == 0
        and names["first"] in who[1]
        else "fail",
        {
            "sign_ins_expired": expired,
            "script_exit": script[0],
            "script_output": script[1],
            "script_message": script[2],
            "terminal_exit": terminal[0],
            "terminal_shown": [
                line
                for line in terminal[1].splitlines()
                if line.strip() and device_code(line, install.base) is None
            ],
            "signed_in_again_elsewhere": terminal[2],
            "sent_before": dict(zip(("model", "gateway", "cloud"), before)),
            "sent_after": dict(zip(("model", "gateway", "cloud"), after)),
            "whoami_after": who[0],
        },
    )

    # DEV-08: the first admin signs in from the CLI and does DEV-02 and
    # DEV-03 in their own clone, within the developer's limits.
    if context["binary"] is None:
        record(
            "DEV-08",
            "not-run",
            {"reason": "KEEPLANE_OPENCODE_V2_BIN does not name the pinned runtime"},
        )
        return
    root = context["root"]
    admin_cli = Developer(
        root / "admin",
        "first-admin",
        context["password"],
        context["binary"],
        install.base,
    )
    clone = sample_repo(root / "admin/sample", context["remote"])
    try:
        signed = admin_cli.run("login", "--server", install.base, "--timeout", "60")
        who = admin_cli.run("whoami")
        listed = admin_cli.run("models", cwd=clone)
        theirs = first.run("models", cwd=repo)
        try:
            shown = sorted(row["id"] for row in json.loads(listed[1])["models"])
            expected = sorted(row["id"] for row in json.loads(theirs[1])["models"])
        except (ValueError, KeyError, TypeError):
            shown, expected = None, []
        # A real model the admin's list shows as not approved, so the
        # project doesn't allow it.
        _, models, _ = context["admin"].fetch("/api/models")
        unapproved = sorted(
            row["id"]
            for row in (models or {}).get("models", [])
            if not row.get("approved")
        )
        unlisted = unapproved[0] if unapproved else None
        before = sent_counts(coder, install)
        outside = (
            admin_cli.run("code", "--model", unlisted, "anything", cwd=clone)
            if unlisted
            else (None, "", "")
        )
        time.sleep(2)
        refused_sent = sent_counts(coder, install)
        chosen = admin_cli.run("use", coder_model, cwd=clone)
        coder.target = clone / "calc.py"
        tools_before, served_before = len(coder.tools), coder.served()
        failing_before = not sample_tests_pass(clone)
        task = admin_cli.run("code", TASK, cwd=clone)
        answers = coder.served() - served_before
        entry = project_entry(context["admin"], context["project_name"])
        users = sorted(row["username"] for row in (entry or {}).get("users", []))
        record(
            "DEV-08",
            "pass"
            if signed[0] == 0
            and signed[1].endswith("Signed in to Keeplane.")
            and who[0] == 0
            and "first-admin" in who[1]
            and listed[0] == 0
            and shown is not None
            and shown == expected
            and coder_model in shown
            and unlisted is not None
            and unlisted not in shown
            and outside[0] == 1
            and outside[2] == coding.NOT_ALLOWED
            and None not in before
            and refused_sent == before
            and chosen[0] == 0
            and chosen[1] == SWITCHED.format(model=coder_model)
            and failing_before
            and task[0] == 0
            and answers >= 3
            and coder.tools[tools_before:] == ["read", "edit"]
            and (clone / "calc.py").read_text() == FIXED
            and changed_files(clone) == ["calc.py"]
            and sample_tests_pass(clone)
            and ANSWER in task[1]
            and coding.USING_SWITCH.format(model=coder_model) in task[2]
            and coding.ANSWERED_BY.format(models=coder_model) in task[2]
            and entry is not None
            and entry["id"] == context["project_id"]
            and entry["initialized"] is False
            and "first-admin" in users
            and names["first"] in users
            else "fail",
            {
                "login_exit": signed[0],
                "whoami_output": who[1],
                "models_exit": listed[0],
                "listed": shown,
                "developer_listed": expected,
                "unapproved_model": unlisted,
                "unlisted_model_exit": outside[0],
                "unlisted_model_message": outside[2],
                "sent_for_unlisted_model": [
                    None if a is None or b is None else b - a
                    for a, b in zip(before, refused_sent)
                ],
                "use_output": chosen[1],
                "test_failed_before": failing_before,
                "code_exit": task[0],
                "model_answers": answers,
                "tool_calls": coder.tools[tools_before:],
                "changed_files": changed_files(clone),
                "test_passes_after": sample_tests_pass(clone),
                "cli_messages": task[2].splitlines(),
                "project_users": users,
                "runtime_errors": task[1].splitlines()[-3:] if task[0] else [],
            },
        )
    finally:
        signed_in = (admin_cli.profile() / "credential.json").exists()
        if signed_in and admin_cli.run("logout")[0]:
            context["failures"].append("first-admin CLI logout failed")


def own_key_cases(record, context):
    """DEV-09 and DEV-10: tasks on a cloud model that takes developers' own keys.

    The fixture provider serves HTTPS with the preview's test certificate, so
    Keeplane sends it a developer's key as it would a real provider. Each key
    is a fresh random one the fixture accepts once its hash is marked; DEV-09
    then marks the second developer's key refused, as a revoked key.
    """
    if context["binary"] is None:
        for identifier in ("DEV-09", "DEV-10"):
            record(
                identifier,
                "not-run",
                {"reason": "KEEPLANE_OPENCODE_V2_BIN does not name the pinned runtime"},
            )
        return
    model, shared = context["own_model"], context["cloud_key"]
    install = context["install"]

    def own_key(developer, cwd):
        """A new key the provider accepts, saved with `keeplane keys set`."""
        key = "own-" + uuid.uuid4().hex + uuid.uuid4().hex
        mark_key(install, key, "accepted")
        before = key_list_status(developer, cwd, model)
        saved = developer.run(
            "keys", "set", "--model", model, "--key-stdin", cwd=cwd, stdin=key + "\n"
        )
        return key, before, saved

    # DEV-09: the provider refuses the second developer's own key during a task.
    second, clone = context["second"], context["clone"]
    key, listed_before, saved = own_key(second, clone)
    mark_key(install, key, "refused")
    before, _ = cloud_state(install) or ({}, "")
    task = second.run("code", "--model", model, "Say hello", cwd=clone)
    after, raw = cloud_state(install) or ({}, "")
    listed = key_list_status(second, clone, model)
    refused_message = coding.KEY_REFUSED.format(model=model)
    accepted_delta = key_calls(after, key)[0] - key_calls(before, key)[0]
    refused_delta = key_calls(after, key)[1] - key_calls(before, key)[1]
    record(
        "DEV-09",
        "pass"
        if listed_before[1:] == (True, "missing")
        and saved[0] == 0
        and json.loads(saved[1] or "{}").get("status") == "added"
        and task[0] == 1
        and refused_message in task[2]
        and coding.ANSWERED_BY.format(models=model) not in task[2]
        and listed == (0, True, "refused")
        and accepted_delta == 0
        and refused_delta >= 1
        and key not in raw
        and key not in task[1] + task[2]
        else "fail",
        {
            "status_before": listed_before[2],
            "set_exit": saved[0],
            "code_exit": task[0],
            "refused_message_shown": refused_message in task[2],
            "cli_messages": [line for line in task[2].splitlines() if line.strip()],
            "keys_list": dict(zip(("exit", "own_key_required", "status"), listed)),
            "provider_accepted_key": accepted_delta,
            "provider_refused_key": refused_delta,
            "key_in_output": key in raw or key in task[1] + task[2],
        },
    )

    # DEV-10: the first developer's task runs on their own key. The fixture
    # sees that key's hash, not the shared key's, and no sign-in of any
    # subscription is anywhere: only the API key the server holds.
    first, repo = context["first"], context["repo"]
    key, listed_before, saved = own_key(first, repo)
    sign_ins = [name for name in RUNTIME_SIGN_INS if (first.home / name).exists()]
    before, _ = cloud_state(install) or ({}, "")
    task = first.run("code", "--model", model, "Say hello", cwd=repo)
    after, raw = cloud_state(install) or ({}, "")
    sign_ins += [name for name in RUNTIME_SIGN_INS if (first.home / name).exists()]
    listed = key_list_status(first, repo, model)
    own_delta = [a - b for a, b in zip(key_calls(after, key), key_calls(before, key))]
    shared_delta = [
        a - b for a, b in zip(key_calls(after, shared), key_calls(before, shared))
    ]
    other_keys = sorted(
        digest
        for digest, seen in after.get("keys", {}).items()
        if digest not in (key_hash(key),) and seen != before.get("keys", {}).get(digest)
    )
    answers = after.get("count", 0) - before.get("count", 0)
    record(
        "DEV-10",
        "pass"
        if listed_before[1:] == (True, "missing")
        and saved[0] == 0
        and json.loads(saved[1] or "{}").get("status") == "added"
        and task[0] == 0
        and "mock cloud answer" in task[1]
        and coding.ANSWERED_BY.format(models=model) in task[2]
        and own_delta[0] >= 1
        and own_delta[1] == 0
        and answers == own_delta[0]
        and shared_delta == [0, 0]
        and not other_keys
        and not sign_ins
        and listed == (0, True, "added")
        and key not in raw
        and shared not in raw
        and key not in task[1] + task[2]
        else "fail",
        {
            "status_before": listed_before[2],
            "set_exit": saved[0],
            "code_exit": task[0],
            "answer_shown": "mock cloud answer" in task[1],
            "cli_messages": [line for line in task[2].splitlines() if line.strip()],
            "provider_answers": answers,
            "own_key_requests": dict(zip(("accepted", "refused"), own_delta)),
            "shared_key_requests": dict(zip(("accepted", "refused"), shared_delta)),
            "other_keys_seen": len(other_keys),
            "fixture_records_only_hashes": key not in raw and shared not in raw,
            "runtime_sign_ins": sign_ins,
            "keys_list": dict(zip(("exit", "own_key_required", "status"), listed)),
            "runtime_errors": task[1].splitlines()[-3:] if task[0] else [],
        },
    )


def restore(install, password, state, failures):
    try:
        admin = Browser(install.base)
        if admin.login("first-admin", password)[0] != 200:
            raise RuntimeError("sign-in failed")
        for model in state["models"]:
            status, _, _ = admin.fetch(
                f"/api/models/{model}/setup", {}, method="DELETE"
            )
            if status not in (200, 404):
                failures.append(f"{model} setup removal returned {status}")
            removed = install.exec(
                "app",
                "python",
                "-c",
                GATEWAY_SCRIPT,
                "DELETE",
                RESOURCE_PATH + "/" + model,
                "-",
                timeout=60,
            )
            if removed.returncode:
                failures.append(f"{model} gateway removal could not be confirmed")
        for user in state["users"]:
            status, _, _ = admin.fetch(f"/api/users/{user}", {}, method="DELETE")
            if status != 200:
                failures.append(f"developer removal returned {status}")
        admin.fetch("/sign-out", method="POST")
    except Exception as error:  # noqa: BLE001 - report, never hide, an incomplete restore.
        failures.append(f"restore raised {type(error).__name__}")


def test_developer_journey():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
    if report["not_run"]:
        pytest.skip("Not run: " + ", ".join(report["not_run"]))


if __name__ == "__main__":
    reason = preview.unavailable_reason()
    if reason:
        print("Not run: " + reason)
        sys.exit(2)
    result = run_cases()
    sys.exit(int(bool(result["failed"]) or result["cleanup"] != "complete"))
