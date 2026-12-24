"""An upgrade that turns the preview's TLS link on, with one model enrolled.

Starts the preview from the release before the link with its own up.py, sets up
a model, then puts this tree's files over it, in the same folder as an operator's
upgrade does, and starts again. It needs a preview that has never been
started (no containers, volumes or runtime folder) and KEEPLANE_UPGRADE_FROM
naming a checkout of the earlier release; its caller prepares both
(checks.yml). See preview-tls-upgrade-live-cases.md.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from tests.e2e import test_preview_sign_in_live as preview
from tests.fixtures.class_runner import ClassRunner
from tests.support.client import BASE, RUNTIME, Browser
from tests.support.reporting import report_path

classes = preview.classes
REPORT = report_path("preview-tls-upgrade-live.json")
CASES = tuple(f"TLS-UPGRADE-0{number}" for number in range(1, 4))
# How much longer than a plain restart an enrolled model may go unanswered.
ALLOWED_EXTRA = 10.0
APPROVALS = (
    "from model_registry.models import ModelApproval as A; "
    "print('APPROVALS', sorted(A.objects.values_list("
    "'model_id', 'gateway_fingerprint', 'approved_classes')))"
)


def copy(source, tree):
    """Put ``source``'s files into ``tree``, keeping what a start made there."""
    shutil.copytree(
        source,
        tree,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            ".git",
            ".keeplane",
            ".venv",
            "__pycache__",
            "dist",
            "node_modules",
            "test-results",
        ),
    )


def up(tree):
    port = BASE.rsplit(":", 1)[1]
    result = subprocess.run(
        [
            sys.executable,
            str(Path(tree) / "deploy/local/up.py"),
            "--port",
            port,
            "--runtime-port",
            str(classes.RUNTIME_PORT),
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    if result.returncode:
        print("\n".join((result.stdout + result.stderr).splitlines()[-30:]))
    return result


def approvals():
    result = classes.compose(
        "exec", "-T", "app", "python", "manage.py", "shell", "-c", APPROVALS
    )
    lines = [x for x in result.stdout.splitlines() if x.startswith("APPROVALS ")]
    assert result.returncode == 0 and lines, "reading the approvals failed"
    return lines[-1]


def restarted(tree, ask):
    """Run ``tree``'s up.py while asking: (its result, seconds not answered)."""
    seen, done = [], threading.Event()

    def poll():
        while not done.is_set():
            started = time.monotonic()
            seen.append((started, ask() == 200, time.monotonic()))
            done.wait(0.5)

    worker = threading.Thread(target=poll)
    worker.start()
    try:
        result = up(tree)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and not (seen and seen[-1][1]):
            time.sleep(1)
    finally:
        done.set()
        worker.join()
    failed = [number for number, row in enumerate(seen) if not row[1]]
    if not failed:
        return result, 0.0
    first, last = failed[0], failed[-1]
    if last == len(seen) - 1:
        return result, float("inf")
    since = seen[first - 1][2] if first else seen[0][0]
    return result, round(seen[last + 1][2] - since, 1)


def run_cases(earlier, tree):
    suffix = uuid.uuid4().hex[:8]
    name, upstream = "tls-up-" + suffix, "tls-up-upstream-" + suffix
    developer_password = uuid.uuid4().hex + uuid.uuid4().hex
    project = str(uuid.uuid4())
    cases = []

    def record(identifier, passed, observed):
        verdict = "pass" if passed else "fail"
        cases.append({"id": identifier, "verdict": verdict, "observed": observed})

    copy(earlier, tree)
    if (classes.REPO / "models").is_dir():
        copy(classes.REPO / "models", tree / "models")
    first = up(tree)
    assert first.returncode == 0, "the earlier release did not start"
    password = (RUNTIME / "first-admin-password").read_text().strip()
    with ClassRunner([upstream], port=classes.RUNNER_PORT):
        admin = Browser()
        assert admin.login("first-admin", password)[0] == 200
        status, _, _ = admin.fetch(
            "/api/data-classes/mode", {"enabled": False}, method="PUT"
        )
        assert status == 200, f"data classes off returned {status}"
        status, _, _ = admin.fetch(
            "/api/users",
            {
                "username": "tls-up-" + suffix,
                "role": "developer",
                "password": developer_password,
            },
            method="POST",
        )
        assert status == 201, f"creating the developer returned {status}"
        developer = Browser()
        assert developer.login("tls-up-" + suffix, developer_password)[0] == 200
        token = classes.bearer(developer)
        status, _, _ = developer.fetch(
            "/api/runtime/projects",
            {"project_id": project, "name": "TLS upgrade " + suffix},
            method="POST",
            csrf=False,
            headers={"Authorization": "Bearer " + token},
        )
        assert status == 200, f"registering the project returned {status}"
        status, result, _ = admin.fetch(
            "/api/models",
            {
                "name": name,
                "model": upstream,
                "source": "runner",
                "address": classes.RUNNER_ADDRESS,
            },
            method="POST",
        )
        assert status == 200, f"adding the model returned {status}: {result}"
        assert preview.wait_for_report(preview.settled(1), timeout=300)

        def ask():
            return preview.guarded(token, project, name)[0]

        approved = approvals()
        record("TLS-UPGRADE-01", ask() == 200, {"model": "answered"})

        # A plain restart of the earlier release is the measure for this one.
        plain, usual = restarted(tree, ask)
        assert plain.returncode == 0, "the earlier release did not start again"
        assert preview.wait_for_report(preview.settled(1), timeout=300)
        copy(classes.REPO, tree)
        upgraded, took = restarted(tree, ask)
        enrolled = preview.wait_for_report(preview.settled(1), timeout=300)
        record(
            "TLS-UPGRADE-02",
            upgraded.returncode == 0
            and "not encrypted" not in upgraded.stdout + upgraded.stderr
            and enrolled
            and took <= usual + ALLOWED_EXTRA,
            {
                "up_exit": upgraded.returncode,
                "plain_restart_seconds": usual,
                "upgrade_seconds": took,
            },
        )
        guard = classes.compose(
            "exec",
            "-T",
            "model-enroller",
            "python",
            "-c",
            "print(open('/installed/gateway.json').read())",
            runtime=True,
        ).stdout
        record(
            "TLS-UPGRADE-03",
            approvals() == approved
            and ask() == 200
            and "app:3443" in guard
            and "app:3000" not in guard,
            {"same_approval": approvals() == approved, "plain": "app:3000" in guard},
        )
    REPORT.write_text(json.dumps({"cases": cases}, indent=2) + "\n")
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return cases


def test_preview_tls_upgrade_live(tmp_path):
    earlier = os.environ.get("KEEPLANE_UPGRADE_FROM")
    if not earlier:
        pytest.skip("KEEPLANE_UPGRADE_FROM does not name an earlier release")
    cases = run_cases(earlier, tmp_path / "preview")
    assert [case["id"] for case in cases] == list(CASES)
    assert all(case["verdict"] == "pass" for case in cases)
