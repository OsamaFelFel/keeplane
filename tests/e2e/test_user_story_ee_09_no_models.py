"""EE-09 (E2E-09), Spec 004 ST12 "No models yet", from the command.

A signed-in developer starts a task with `keeplane code` on an install where
no model is registered. The command says no models are available yet and sends
nothing: the stand-in runner, the guarded gateway and the cloud-provider
fixture see no new request. It must run before any model exists, so the
user-story job runs this side first (the order rule in user-story-cases.md).
See user-story-cases.md.
"""

import json
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.fixtures.journey_coder import JourneyCoder
from tests.support.client import Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only, pytest.mark.user_story]

REPORT = report_path("user-story-ee-09.json")
# The words of the spec scenario: no models yet, and nothing was sent.
SAID = ("No models are available for this project yet", "nothing was sent")


def settled_counts(coder, install, window=6, limit=40):
    """The counts once they have stayed the same for ``window`` seconds.

    A request the command sent late would show in the stand-in at once and in
    the gateway's request log within a second or two; six seconds with no
    change, read every two, is well past that, so a late send cannot pass.
    """
    deadline = time.monotonic() + limit
    last, since = None, time.monotonic()
    while time.monotonic() < deadline:
        now = journey.sent_counts(coder, install)
        if now != last:
            last, since = now, time.monotonic()
        elif time.monotonic() - since >= window:
            return now
        time.sleep(2)
    raise AssertionError("The counts did not settle: " + repr(last))


def test_ee_09_no_models_yet_the_command_says_so_and_sends_nothing():
    # Nothing here skips: a missing preview or runtime is a failure.
    reason = preview.unavailable_reason()
    assert reason is None, reason
    binary = journey.runtime_binary()
    assert binary is not None, "KEEPLANE_OPENCODE_V2_BIN must name the pinned runtime"
    install = journey.PREVIEW
    suffix = uuid.uuid4().hex[:8]
    name, secret = "ee09-dev-" + suffix, uuid.uuid4().hex + uuid.uuid4().hex
    remote = f"https://git.example.test/ee09/sample-{suffix}.git"
    admin = Browser(install.base)
    assert admin.login("first-admin", install.secret("first-admin-password"))[0] == 200
    created = None
    observed = {}
    try:
        # Given: the install has registered no models (no set-up model at all).
        status, listing, _ = admin.fetch("/api/models")
        assert status == 200, status
        assert [row["id"] for row in listing["models"] if row.get("approved")] == [], (
            "A model is already set up; EE-09 runs before any model exists"
        )
        status, user, _ = admin.fetch(
            "/api/users",
            {"username": name, "role": "developer", "password": secret},
            method="POST",
        )
        assert status == 201, status
        created = user["id"]
        # A stand-in on the runner address, serving a model no one registered.
        with (
            tempfile.TemporaryDirectory(prefix="keeplane-ee09-") as directory,
            JourneyCoder(
                ["ee09-unregistered-" + suffix], port=install.runner_port
            ) as coder,
        ):
            developer = journey.Developer(
                Path(directory) / "dev", name, secret, binary, install.base
            )
            code, out, err = developer.run(
                "login", "--server", install.base, "--timeout", "60"
            )
            assert code == 0 and out.endswith("Signed in to Keeplane."), (
                code,
                out[-200:],
            )
            repo = journey.sample_repo(Path(directory) / "dev/sample", remote)

            # When: the developer starts a task in the CLI.
            before = journey.sent_counts(coder, install)
            assert None not in before, before
            code, out, err = developer.run("code", journey.TASK, cwd=repo)
            after = settled_counts(coder, install)

            # Then: the CLI says no models are available yet, and nothing is sent.
            observed = {
                "exit": code,
                "said": [phrase in out + err for phrase in SAID],
                "counts_before": before,
                "counts_after": after,
                "files_changed": journey.changed_files(repo),
                # `code` registers the project before it asks for models, and
                # Keeplane has no way to remove a project: this record stays.
                "project_left_behind": journey.project_entry(
                    admin, "ee09/sample-" + suffix
                )
                is not None,
            }
            assert code != 0, observed
            assert all(phrase in out + err for phrase in SAID), (out + err)[-300:]
            assert after == before, observed
            assert observed["files_changed"] == []
    finally:
        removed = None
        if created:
            removed = admin.fetch(f"/api/users/{created}", {}, method="DELETE")[0]
        REPORT.write_text(
            json.dumps(
                {"id": "EE-09", "observed": observed, "developer_removed": removed},
                indent=2,
            )
            + "\n"
        )
    assert removed == 200, removed
