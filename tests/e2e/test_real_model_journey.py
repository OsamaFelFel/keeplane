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
sent only to the admin API over loopback, and the file is deleted
before it is sent. The developer's CLI and the runtime it starts get a
minimal environment with no key and no path to the file.
"""

import json
import os
import subprocess
import sys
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


PRICES = (
    Path(__file__).resolve().parents[2]
    / "components/control-plane/model_registry/prices/list-prices.json"
)
# The preview's addresses that send a provider's calls to the fixture instead.
FIXTURE_ADDRESS = {
    "anthropic": "PREVIEW_ANTHROPIC_BASE_URL",
    "openai": "PREVIEW_OPENAI_BASE_URL",
}
UNPRIVILEGED = 65534


def has_list_price(provider, model):
    rows = json.loads(PRICES.read_text())["prices"]
    return any(r["provider"] == provider and r["model"] == model for r in rows)


def preview_is_real(install, provider):
    """True only when the app answers and its fixture address is empty.

    The variable is always set in the preview's app (empty in real mode), so a
    failed exec, a missing Docker or any other error counts as not real.
    """
    result = install.exec(
        "app", "sh", "-c", f'printf %s "${{{FIXTURE_ADDRESS[provider]}-}}"'
    )
    return result.returncode == 0 and not result.stdout.strip()


def unprivileged(arguments, directory, home, timeout=60):
    """Run a command in the sample repo as the unprivileged user, with a bare environment.

    Used for everything that runs files the model may have written (the sample's
    tests, Git with the repo's own config), so none of it runs as root.
    """
    extra = {}
    if os.geteuid() == 0:
        extra = {"user": UNPRIVILEGED, "group": UNPRIVILEGED, "extra_groups": []}
    return subprocess.run(
        arguments,
        cwd=directory,
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        **extra,
    )


def sample_passes(directory, home):
    return (
        unprivileged([sys.executable, "test_calc.py"], directory, home).returncode == 0
    )


class Developer(journey.Developer):
    """The developer's CLI and runtime, run without the test's privileges.

    The runtime's tool calls run shell commands. As root in the CI container
    they could use the Docker socket and read the test process, so each
    process runs as an unprivileged user that owns only the developer's home
    and the sample repo. Elsewhere (a hand run as a normal user) it runs as
    that user.
    """

    def run(self, *arguments, cwd=None, timeout=300, stdin=None):
        extra = {}
        if os.geteuid() == 0:
            extra = {"user": UNPRIVILEGED, "group": UNPRIVILEGED, "extra_groups": []}
        result = subprocess.run(
            [sys.executable, str(preview.CLI), *arguments],
            env=self.env,
            cwd=cwd or self.home,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **extra,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()


def hand_over(root):
    """Give the developer's folders to the unprivileged user when running as root."""
    if os.geteuid() != 0:
        return
    root.chmod(0o755)
    for path in (root / "dev", *(root / "dev").rglob("*")):
        os.chown(path, UNPRIVILEGED, UNPRIVILEGED, follow_symlinks=False)


def changed_files(directory, home):
    result = unprivileged(["git", "diff", "--name-only"], directory, home, timeout=30)
    return result.stdout.split()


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
    # Fail before any money is spent.
    if not has_list_price(provider, upstream):
        pytest.fail(
            f"{upstream} has no row for {provider} in the shipped price list, so "
            "its cost could not be estimated. Use a priced model."
        )
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    if not preview_is_real(journey.PREVIEW, provider):
        pytest.fail(
            f"The preview sends {provider} calls to the fixture provider. Start it "
            "with KEEPLANE_REAL_PROVIDERS=1 python3 deploy/local/up.py."
        )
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
        developer = Developer(root / "dev", username, secret, binary, install.base)
        repo = journey.sample_repo(root / "dev/sample", remote)
        hand_over(root)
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
            # Listed first, so clean-up removes it even if the add times out.
            state["models"].append(model_name)
            status, message = add_model(admin, model_name, provider, upstream, key)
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
            failing_before = not sample_passes(repo, developer.home)
            code, out, err = developer.run(
                "code", "--model", model_name, journey.TASK, cwd=repo, timeout=900
            )
            passes_after = sample_passes(repo, developer.home)
            answered = coding.ANSWERED_BY.format(models=model_name) in err
            steps["RM-03"] = failing_before and code == 0 and passes_after and answered
            observed.update(
                test_failed_before=failing_before,
                code_exit=code,
                test_passes_after=passes_after,
                answered_by_model=answered,
                changed_files=changed_files(repo, developer.home),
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
                and any(
                    line.startswith(model_name) and "$" in line
                    for line in shown_usage[1].splitlines()
                )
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
