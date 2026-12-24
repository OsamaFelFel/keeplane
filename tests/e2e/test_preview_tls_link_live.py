"""The TLS link from the preview's gateway to the app, through the real gateway.

Run against the protected Docker preview started by deploy/local/up.py. It adds
a runner model and a model on developers' own keys, so one request each goes
through the entry check, the model's check and the personal-key exchange, then
starts the preview again with up.py. See preview-tls-link-live-cases.md.
"""

import hashlib
import json
import subprocess
import sys
import uuid

import pytest

from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.fixtures.class_runner import ClassRunner
from tests.support.client import BASE, RUNTIME, Browser
from tests.support.reporting import report_path

classes = preview.classes
REPORT = report_path("preview-tls-link-live.json")
CASES = tuple(f"TLS-LIVE-0{number}" for number in range(1, 6))
ENROLL_TIMEOUT = 300
KEPT_SCRIPT = """
import os, time
deadline = time.monotonic() + 40
while not os.path.exists("/installed/woken.json") and time.monotonic() < deadline:
    time.sleep(1)
print(os.path.exists("/installed/woken.json"))
"""


def inside(service, script):
    result = classes.compose(
        "exec", "-T", service, "python", "-c", script, runtime=True, timeout=60
    )
    assert result.returncode == 0, f"reading in {service} failed"
    return result.stdout


def callbacks():
    """The guard's calls to the app: (host:port values, how many name a CA)."""
    guard = json.loads(
        inside("model-enroller", "print(open('/installed/gateway.json').read())")
    )
    hosts, secured = [], []

    def walk(value):
        if isinstance(value, dict):
            host = value.get("host")
            if isinstance(host, str) and host.startswith("app:"):
                hosts.append(host)
                secured.append("backendTLS" in json.dumps(value))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(guard)
    return hosts, sum(secured)


def enroller_log():
    result = classes.compose(
        "--profile",
        "runtime",
        "logs",
        "--no-color",
        "--no-log-prefix",
        "model-enroller",
        runtime=True,
        timeout=60,
    )
    return result.stdout.splitlines()


def mounts():
    """Each service's mounts, from the containers Compose made."""
    listed = classes.compose("ps", "-a", "-q", runtime=True, timeout=60)
    result = subprocess.run(
        ["docker", "inspect", *listed.stdout.split()],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return {
        item["Config"]["Labels"]["com.docker.compose.service"]: [
            f"{mount.get('Name') or mount.get('Source')}:{mount['Destination']}"
            for mount in item["Mounts"]
        ]
        for item in json.loads(result.stdout)
    }


def ca_digest():
    return hashlib.sha256((RUNTIME / "app-link/ca/ca.pem").read_bytes()).hexdigest()


def run_cases():
    suffix = uuid.uuid4().hex[:8]
    runner_model, own_model = "tls-runner-" + suffix, "tls-own-" + suffix
    upstream, developer_name = "tls-upstream-" + suffix, "tls-live-" + suffix
    developer_password = uuid.uuid4().hex + uuid.uuid4().hex
    project = str(uuid.uuid4())
    password = (RUNTIME / "first-admin-password").read_text().strip()
    key = "own-" + uuid.uuid4().hex + uuid.uuid4().hex
    cases, failures = [], []
    state = {"mode": None, "developer": None, "models": []}
    admin = Browser()

    def record(identifier, passed, observed):
        verdict = "pass" if passed else "fail"
        cases.append({"id": identifier, "verdict": verdict, "observed": observed})

    def approvals():
        _, listing, _ = admin.fetch("/api/models")
        return sorted(r["id"] for r in listing.get("models", []) if r.get("approved"))

    def asked(token):
        """One request per model: the statuses, and the fixture's use of the key."""
        before = journey.key_calls(journey.cloud_state(journey.PREVIEW)[0], key)[0]
        statuses = [
            preview.guarded(token, project, model)[0]
            for model in (runner_model, own_model)
        ]
        after = journey.key_calls(journey.cloud_state(journey.PREVIEW)[0], key)[0]
        return statuses, after - before

    with ClassRunner([upstream], port=classes.RUNNER_PORT):
        try:
            assert admin.login("first-admin", password)[0] == 200
            state["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            if state["mode"]:
                status, _, _ = admin.fetch(
                    "/api/data-classes/mode", {"enabled": False}, method="PUT"
                )
                assert status == 200, f"data classes off returned {status}"
            count = state["count"] = len(approvals())
            assert preview.wait_for_report(
                preview.settled(count), timeout=ENROLL_TIMEOUT
            ), "the model enroller did not settle before the cases"
            status, user, _ = admin.fetch(
                "/api/users",
                {
                    "username": developer_name,
                    "role": "developer",
                    "password": developer_password,
                },
                method="POST",
            )
            assert status == 201, f"creating the developer returned {status}"
            state["developer"] = user["id"]
            developer = Browser()
            assert developer.login(developer_name, developer_password)[0] == 200
            token = classes.bearer(developer)
            bearer = {"Authorization": "Bearer " + token}
            status, _, _ = developer.fetch(
                "/api/runtime/projects",
                {"project_id": project, "name": "TLS live " + suffix},
                method="POST",
                csrf=False,
                headers=bearer,
            )
            assert status == 200, f"registering the project returned {status}"
            mark = len(enroller_log())
            for payload in (
                {
                    "name": runner_model,
                    "model": upstream,
                    "source": "runner",
                    "address": classes.RUNNER_ADDRESS,
                },
                {
                    "name": own_model,
                    "model": journey.OWN_KEY_UPSTREAM,
                    "source": "openai",
                    "key_choice": "personal",
                },
            ):
                status, result, _ = admin.fetch("/api/models", payload, method="POST")
                assert status == 200, f"adding a model returned {status}: {result}"
                state["models"].append(payload["name"])
            enrolled = preview.wait_for_report(
                preview.settled(count + 2), timeout=ENROLL_TIMEOUT
            )
            journey.mark_key(journey.PREVIEW, key, "accepted")
            status, _, _ = developer.fetch(
                "/api/runtime/provider-keys",
                {"model_id": own_model, "key": key},
                method="PUT",
                csrf=False,
                headers=bearer,
            )
            assert status == 200, f"saving the developer's key returned {status}"

            # 01: every call the guard makes to the app is on TLS.
            hosts, secured = callbacks()
            record(
                "TLS-LIVE-01",
                enrolled
                and hosts
                and set(hosts) == {"app:3443"}
                and secured == len(hosts),
                {"calls": sorted(set(hosts)), "count": len(hosts), "secured": secured},
            )

            # 02: and the requests that need all three calls are answered.
            statuses, used = asked(token)
            record(
                "TLS-LIVE-02",
                statuses == [200, 200] and used == 1,
                {"statuses": statuses, "own_key_used": used},
            )

            # 03: the model change woke the gateway, and nothing was refused
            # since; earlier suites restart gateways, which the log still holds.
            # The wake keeps the rows in a later pass, seconds after it starts.
            kept = inside("model-enroller", KEPT_SCRIPT).strip()
            lines = enroller_log()[mark:]
            woken = sum("they changed." in line for line in lines)
            refused = [line for line in lines if "not rewritten" in line]
            record(
                "TLS-LIVE-03",
                kept == "True" and woken >= 1 and not refused,
                {"woken_file": kept, "change_wakes": woken, "refused": refused},
            )

            # 04: who can read what.
            held = mounts()
            link = {
                service: sorted(m for m in found if "app-link" in m)
                for service, found in held.items()
            }
            key_volume = sorted(
                s for s, found in link.items() if any("app-link-key" in m for m in found)
            )
            ca_key = [
                s for s, found in held.items() if any("ca-key" in m for m in found)
            ]
            record(
                "TLS-LIVE-04",
                key_volume == ["account-volume-init", "app"] and not ca_key,
                {"key_volume": key_volume, "ca_key_mounted_in": ca_key},
            )

            # 05: started again, the same CA and approvals, and still answering.
            before, approved = ca_digest(), approvals()
            port = BASE.rsplit(":", 1)[1].strip("/")
            started = subprocess.run(
                [
                    sys.executable,
                    str(classes.REPO / "deploy/local/up.py"),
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
            again = preview.wait_for_report(
                preview.settled(count + 2), timeout=ENROLL_TIMEOUT
            )
            admin = Browser()
            assert admin.login("first-admin", password)[0] == 200
            hosts, secured = callbacks()
            statuses, used = asked(token)
            # up.py made a new enroller, so its log is this start's alone.
            lines = enroller_log()
            start = sum("the enroller started." in line for line in lines)
            refused = [line for line in lines if "not rewritten" in line]
            record(
                "TLS-LIVE-05",
                started.returncode == 0
                and "not encrypted" not in started.stdout + started.stderr
                and again
                and ca_digest() == before
                and approvals() == approved
                and set(hosts) == {"app:3443"}
                and statuses == [200, 200]
                and start == 1
                and not refused,
                {
                    "start_wakes": start,
                    "refused": refused,
                    "up_exit": started.returncode,
                    "same_ca": ca_digest() == before,
                    "same_approvals": approvals() == approved,
                    "calls": sorted(set(hosts)),
                    "statuses": statuses,
                },
            )
        finally:
            restore(password, state, failures)
    report = {
        "failed": sum(case["verdict"] == "fail" for case in cases),
        "cleanup": "complete" if not failures else failures,
        "cases": cases,
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return report


def restore(password, state, failures):
    try:
        admin = Browser()
        if admin.login("first-admin", password)[0] != 200:
            raise RuntimeError("sign-in failed")
        for model in state["models"]:
            status, _, _ = admin.fetch(f"/api/models/{model}/setup", {}, method="DELETE")
            if status not in (200, 404):
                failures.append(f"model removal returned {status}")
        if state["developer"]:
            status, _, _ = admin.fetch(
                f"/api/users/{state['developer']}", {}, method="DELETE"
            )
            if status != 200:
                failures.append(f"developer removal returned {status}")
        if state["mode"]:
            status, _, _ = admin.fetch(
                "/api/data-classes/mode", {"enabled": True}, method="PUT"
            )
            if status != 200:
                failures.append(f"turning data classes back on returned {status}")
        admin.fetch("/sign-out", method="POST")
        # A removal holds the enroller for minutes; the next suite starts after.
        if state["models"] and not preview.wait_for_report(
            preview.settled(state["count"]), timeout=ENROLL_TIMEOUT
        ):
            failures.append("the model enroller did not settle after removal")
    except Exception as error:  # noqa: BLE001 - report, never hide, an incomplete restore.
        failures.append(f"restore raised {type(error).__name__}")


def test_preview_tls_link_live():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
