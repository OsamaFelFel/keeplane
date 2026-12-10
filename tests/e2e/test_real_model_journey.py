"""The developer journey on one real cloud model (milestone "A real coding task").

An admin adds a real model (Anthropic or OpenAI) on a shared key, a developer
signs in from the CLI, lists the model, runs ``keeplane code`` on the sample
repo with the pinned OpenCode 2.0.27 runtime, and reads their usage. The
preview must run with real providers (``KEEPLANE_REAL_PROVIDERS=1 python3
deploy/local/up.py``). See real-model-journey-cases.md.

Inputs, all from the environment, never the key itself:
``KEEPLANE_REAL_PROVIDER`` (``anthropic`` or ``openai``),
``KEEPLANE_REAL_PROVIDER_KEY_FILE`` (a private file holding the key) and
optionally ``KEEPLANE_REAL_MODEL`` (an upstream model ID to use instead of the
default). Without the first two, the test skips.

The key is read once, wrapped so that no repr, message or report can show it,
sent only to the admin API over loopback, and the file is deleted straight
after the model is added. The developer's CLI and the runtime it starts get a
minimal environment with no key and no path to the file.
"""

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from components.cli import coding, project_identity
from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.support.client import Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only]

REPORT = report_path("real-model-journey.json")
# Priced rows in components/control-plane/model_registry/prices/list-prices.json.
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-5-mini"}
KEY_FILE_VARIABLE = "KEEPLANE_REAL_PROVIDER_KEY_FILE"
CASES = ("RM-01", "RM-02", "RM-03", "RM-04", "RM-05")


class Secret:
    """A provider key that cannot be printed by accident."""

    def __init__(self, value):
        self._value = value

    def reveal(self):
        return self._value

    def appears_in(self, *texts):
        return any(self._value in text for text in texts)

    def __repr__(self):
        return "<provider key hidden>"

    __str__ = __repr__


def configuration():
    """(provider, upstream model, key file) or None when no real key is given."""
    provider = os.environ.get("KEEPLANE_REAL_PROVIDER", "")
    key_file = os.environ.get(KEY_FILE_VARIABLE, "")
    if provider not in DEFAULT_MODELS or not key_file:
        return None
    model = os.environ.get("KEEPLANE_REAL_MODEL", "").strip()
    return provider, model or DEFAULT_MODELS[provider], Path(key_file)


def take_key(path):
    """Read the key and delete its file, so nothing the runtime runs can read it."""
    key = Secret(path.read_text().strip())
    path.unlink()
    return key


def add_model(admin, name, provider, upstream, key):
    """The admin's Add model call on a shared key: (status, a message without the key)."""
    status, result, _ = admin.fetch(
        "/api/models",
        {
            "name": name,
            "model": upstream,
            "source": provider,
            "key_choice": "shared",
            "shared_key": key.reveal(),
            "approved_classes": ["Public"],
        },
        method="POST",
    )
    message = ""
    if isinstance(result, dict):
        message = str(result.get("error", ""))[:300]
    if key.appears_in(message):
        message = "(withheld)"
    return status, message


def write_report(key, provider, upstream, project_id, steps, observed, failures):
    report = {
        "suite": "Real-model developer journey",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "provider": provider,
        "model": upstream,
        "runtime": "OpenCode 2.0.27 (pinned)",
        "project_id": project_id,
        "cases": steps,
        "observed": observed,
        "cleanup": "complete" if not failures else "; ".join(failures),
        "passed": all(steps.get(case) for case in CASES),
    }
    text = json.dumps(report, indent=2)
    if key.appears_in(text):
        REPORT.write_text("{}\n")
        pytest.fail("The report would hold the provider key, so it was not written")
    REPORT.write_text(text + "\n")
    return report


def test_real_model_journey():
    given = configuration()
    if given is None:
        pytest.skip(
            "No real provider key: set KEEPLANE_REAL_PROVIDER and "
            f"{KEY_FILE_VARIABLE} (see real-model-journey-cases.md)."
        )
    provider, upstream, key_file = given
    if not key_file.is_file():
        pytest.skip("The key file named by " + KEY_FILE_VARIABLE + " does not exist.")
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    binary = journey.runtime_binary()
    if binary is None:
        pytest.skip("KEEPLANE_OPENCODE_V2_BIN does not name the pinned runtime")
    # The key never stays in this process's environment, only its file path did.
    os.environ.pop(KEY_FILE_VARIABLE, None)
    key = take_key(key_file)

    install = journey.PREVIEW
    suffix = uuid.uuid4().hex[:8]
    model_name = f"real-{provider}-{suffix}"
    remote = f"https://git.example.test/real/sample-{suffix}.git"
    project_id = project_identity.remote_project(remote).id
    password = install.secret("first-admin-password")
    username, secret = "real-dev-" + suffix, uuid.uuid4().hex + uuid.uuid4().hex
    state = {"users": [], "models": []}
    failures, steps, observed = [], {}, {}
    approved_before = []
    admin = Browser(install.base)

    with tempfile.TemporaryDirectory(prefix="keeplane-real-") as directory:
        root = Path(directory)
        developer = journey.Developer(
            root / "dev", username, secret, binary, install.base
        )
        repo = journey.sample_repo(root / "dev/sample", remote)
        try:
            if admin.login("first-admin", password)[0] != 200:
                pytest.fail("The first admin could not sign in")
            _, listing, _ = admin.fetch("/api/models")
            approved_before = [m["id"] for m in listing["models"] if m.get("approved")]
            if not install.settled(preview.settled(len(approved_before)), 300):
                pytest.fail("The model enroller did not settle before the journey")
            status, user, _ = admin.fetch(
                "/api/users",
                {"username": username, "role": "developer", "password": secret},
                method="POST",
            )
            if status != 201:
                pytest.fail(f"Creating the developer returned {status}")
            state["users"].append(user["id"])

            # RM-01: the admin adds the real model on a shared key.
            status, message = add_model(admin, model_name, provider, upstream, key)
            state["models"].append(model_name)
            steps["RM-01"] = status == 200
            observed["add_status"] = status
            if status != 200:
                pytest.fail(f"Adding the real model returned {status}: {message}")
            if not install.settled(preview.settled(len(approved_before) + 1), 180):
                pytest.fail("The model enroller did not enroll the real model")

            # RM-02: sign in, then the model is on the developer's list.
            code, out, err = developer.run(
                "login", "--server", install.base, "--timeout", "60"
            )
            who = developer.run("whoami")
            listed = developer.run("models", cwd=repo)
            try:
                shown = {row["id"] for row in json.loads(listed[1])["models"]}
            except (ValueError, KeyError, TypeError):
                shown = set()
            steps["RM-02"] = (
                code == 0
                and out.endswith("Signed in to Keeplane.")
                and who[0] == 0
                and username in who[1]
                and listed[0] == 0
                and model_name in shown
            )
            observed.update(
                login_exit=code, models_exit=listed[0], listed=model_name in shown
            )

            # RM-03: one real coding task fixes the sample's failing test.
            failing_before = not journey.sample_tests_pass(repo)
            code, out, err = developer.run(
                "code", "--model", model_name, journey.TASK, cwd=repo, timeout=900
            )
            tests_pass = journey.sample_tests_pass(repo)
            answered = coding.ANSWERED_BY.format(models=model_name) in err
            steps["RM-03"] = failing_before and code == 0 and tests_pass and answered
            observed.update(
                test_failed_before=failing_before,
                code_exit=code,
                test_passes_after=tests_pass,
                answered_by_model=answered,
                changed_files=journey.changed_files(repo),
                cli_messages_tail=[
                    line for line in err.splitlines() if not key.appears_in(line)
                ][-5:],
            )
            code_texts = (out, err)

            # RM-04: usage shows tokens and an estimated cost for the model.
            shown_usage = developer.run("usage", cwd=repo)
            _, rows = journey.usage_rows(install.base, developer.token())
            row = rows.get(model_name) or {}
            today = row.get("today") or {}
            tokens = (today.get("input_tokens", 0), today.get("output_tokens", 0))
            cost = Decimal(today.get("estimated_cost") or "0")
            steps["RM-04"] = (
                shown_usage[0] == 0
                and model_name in shown_usage[1]
                and tokens[0] > 0
                and tokens[1] > 0
                and row.get("cost_status") == "estimate"
                and cost > 0
            )
            observed.update(
                input_tokens=tokens[0],
                output_tokens=tokens[1],
                requests=today.get("requests"),
                estimated_cost_usd=str(cost),
                cost_status=row.get("cost_status"),
            )

            # RM-05: sign out, and the key was never shown anywhere.
            out_logout = developer.run("logout")
            profile = developer.profile() / "credential.json"
            texts = (*code_texts, shown_usage[1], shown_usage[2], listed[1], listed[2])
            steps["RM-05"] = (
                out_logout[0] == 0
                and not profile.exists()
                and not key.appears_in(*texts)
                and not key.appears_in(json.dumps(observed))
            )
        finally:
            signed_in = (developer.profile() / "credential.json").exists()
            if signed_in and developer.run("logout")[0]:
                failures.append("developer logout failed")
            journey.restore(install, password, state, failures)
            if state["models"] and not install.settled(
                preview.settled(len(approved_before)), 300
            ):
                failures.append("the model enroller did not settle after clean-up")
            report = write_report(
                key, provider, upstream, project_id, steps, observed, failures
            )

    failed = [case for case in CASES if not steps.get(case)]
    assert not failed, "Failed cases: " + ", ".join(failed)
    assert report["cleanup"] == "complete", report["cleanup"]
