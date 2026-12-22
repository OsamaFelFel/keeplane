"""A plain gateway restart leaves protected models serving.

Run against the Docker preview started by ``python3 deploy/local/up.py``. One
model is set up, then the gateway container is restarted, nothing else: twice
with the model enroller left running and twice with it stopped. After each
restart the applied state Keeplane fingerprints must be the one enrolled, and a
request through the guarded port must be served. In between, the enroller is
started again and must find the enrolment up to date. See
gateway-restart-live-cases.md.
"""

import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

import pytest

from tests.e2e import test_model_setup_live as setup
from tests.e2e import test_preview_sign_in_live as preview
from tests.e2e import test_project_classes_live as classes
from tests.fixtures.class_runner import ClassRunner
from tests.support.client import RUNTIME, Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only]

REPORT = report_path("gateway-restart-live.json")
CASES = tuple(f"GRS-LIVE-0{number}" for number in range(1, 6))
# The gateway is back within seconds; nothing has to act after it for a request
# to be served, so this is far longer than a restart needs.
SERVED_WITHIN = 45
# Digests only: nothing of the configuration or the applied state is printed.
PROBE = """
import json, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from common.api import MODEL_GATEWAY as gateway
from django.conf import settings
from integrations.gateway.agentgateway.applied import applied_fingerprint, read_applied
from model_registry.installed_runtime import digest, manifest
applied = read_applied(gateway)
enrolled = manifest(settings.RUNTIME_GUARD_MANIFEST_FILE)
created = [model['created'] for row in applied['backends']
    for model in row['backend'].get('llmRouter', {}).get('target', {}).get('models', [])]
live = {'file_digest': digest(gateway.request('/api/config')[1]),
    'effective_digest': digest(gateway.request('/api/config/effective')[1]),
    'applied_digest': applied_fingerprint(applied)}
print(json.dumps({'changed': [key for key in live if live[key] != enrolled[key]],
    'created': created}))
"""


def probe():
    """Which digests differ from the enrolled ones, or None while unreadable."""
    result = classes.compose(
        "exec", "-T", "app", "python", "-c", PROBE, runtime=True, timeout=60
    )
    if result.returncode:
        return None
    return json.loads(result.stdout.splitlines()[-1])


def enroller(command):
    result = classes.compose(
        "--profile", "runtime", command, "model-enroller", runtime=True, timeout=90
    )
    if result.returncode:
        raise RuntimeError(f"Could not {command} the model enroller")


def restart_gateway():
    """Restart the gateway container and nothing else; True if it did restart."""
    before = setup.gateway_started()
    # `created` counts whole seconds: keep the two starts apart.
    time.sleep(2)
    listed = classes.compose("ps", "-q", "gateway", runtime=True, timeout=30)
    subprocess.run(
        ["docker", "restart", listed.stdout.split()[0]],
        capture_output=True,
        timeout=90,
        check=True,
    )
    return setup.gateway_started() not in (None, before)


def restarted_case(token, project, name):
    """One restart: what differs from the enrolment, and when it serves again."""
    earlier = probe()
    began = time.monotonic()
    restarted = restart_gateway()
    answer, served = None, None
    while time.monotonic() - began < SERVED_WITHIN:
        answer = preview.guarded(token, project, name)
        if answer[0] == 200:
            served = round(time.monotonic() - began, 1)
            break
        time.sleep(1)
    later = probe()
    return (
        restarted
        and served is not None
        and earlier is not None
        and later is not None
        and earlier["changed"] == later["changed"] == []
        # The gateway did restamp its models, so the case exercised it.
        and earlier["created"] != later["created"],
        {
            "gateway_restarted": restarted,
            "last_answer": answer,
            "served_after_seconds": served,
            "digests_changed": later and later["changed"],
            "start_times_changed": bool(
                earlier and later and earlier["created"] != later["created"]
            ),
        },
    )


def enroller_started_again(token, project, name, count):
    """The enroller, started again, changes nothing and calls keep being served."""
    mark = len(preview.enroller_reports())
    before = preview.guarded(token, project, name)
    enroller("restart")
    current = preview.settled(count)[1]  # "Protected access is up to date: ..."
    seen = setup.wait_after(mark, (current,), timeout=90)
    after = preview.guarded(token, project, name)
    return (
        before[0] == after[0] == 200 and seen is not None and set(seen) == {current},
        {"before": before, "enroller_reports": seen, "after": after},
    )


def run_cases():
    suffix = uuid.uuid4().hex[:8]
    name, upstream = "grs-" + suffix, "grs-upstream-" + suffix
    project = str(uuid.uuid4())
    password = (RUNTIME / "first-admin-password").read_text().strip()
    developer_name = "restart-live-" + suffix
    developer_password = uuid.uuid4().hex + uuid.uuid4().hex
    cases, failures = [], []
    state = {"mode": None, "developer": None, "gateway": False, "setup": False}
    count = 0
    admin = Browser()

    with ClassRunner([upstream], port=classes.RUNNER_PORT):
        try:
            assert admin.login("first-admin", password)[0] == 200
            state["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            if state["mode"]:
                status = admin.fetch(
                    "/api/data-classes/mode", {"enabled": False}, method="PUT"
                )[0]
                assert status == 200
            listing = admin.fetch("/api/models")[1]
            count = sum(bool(row.get("approved")) for row in listing["models"])
            if not preview.wait_for_report(
                preview.settled(count), timeout=setup.HOLD_TIMEOUT
            ):
                raise RuntimeError("The model enroller did not settle before the cases")

            status, user, _ = admin.fetch(
                "/api/users",
                {
                    "username": developer_name,
                    "role": "developer",
                    "password": developer_password,
                },
                method="POST",
            )
            assert status == 201
            state["developer"] = user["id"]
            developer = Browser()
            assert developer.login(developer_name, developer_password)[0] == 200
            token = classes.bearer(developer)
            status = developer.fetch(
                "/api/runtime/projects",
                {"project_id": project, "name": "Gateway restart " + suffix},
                method="POST",
                csrf=False,
                headers={"Authorization": "Bearer " + token},
            )[0]
            assert status == 200

            state["gateway"] = setup.put_outside(name, upstream) == 200
            mark = len(preview.enroller_reports())
            status = admin.fetch(
                f"/api/models/{name}/setup", {"key_choice": "none"}, method="POST"
            )[0]
            state["setup"] = status == 200
            if not setup.wait_after(mark, preview.settled(count + 1), timeout=120):
                raise RuntimeError("The model was not enrolled")
            if preview.guarded(token, project, name)[0] != 200:
                raise RuntimeError("The model was not served before any restart")

            for number, identifier in enumerate(CASES):
                if number == 2:
                    passed, observed = enroller_started_again(
                        token, project, name, count + 1
                    )
                else:
                    if number == 3:
                        enroller("stop")
                    passed, observed = restarted_case(token, project, name)
                    observed["enroller"] = "stopped" if number > 2 else "left running"
                cases.append(
                    {
                        "id": identifier,
                        "verdict": "pass" if passed else "fail",
                        "observed": observed,
                    }
                )
        finally:
            # A container that shares the gateway's network keeps the one it
            # started in, so the enroller is started again after the restarts.
            try:
                enroller("stop")
                enroller("start")
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                failures.append("the model enroller did not start again")
            setup.restore(admin, password, name, state, failures)
            if state["gateway"] and not preview.wait_for_report(
                preview.settled(count), timeout=setup.HOLD_TIMEOUT
            ):
                failures.append("the model enroller did not settle after clean-up")
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "A plain restart of the preview's guarded gateway",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}; {REPORT}"
    )
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return report


def test_gateway_restart_live():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"


if __name__ == "__main__":
    reason = preview.unavailable_reason()
    if reason:
        print("Not run: " + reason)
        sys.exit(2)
    result = run_cases()
    sys.exit(int(bool(result["failed"]) or result["cleanup"] != "complete"))
