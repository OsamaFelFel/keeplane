"""Closing the preview's plain port to the gateway, through the real gateway.

Run last against the protected Docker preview started by deploy/local/up.py:
the port stays closed. It adds a runner model and a model on developers' own
keys, closes the port with up.py, and starts once more. See
preview-close-plain-live-cases.md.
"""

import json
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

from tests.e2e import test_developer_journey as journey
from tests.e2e import test_preview_sign_in_live as preview
from tests.e2e import test_preview_tls_link_live as link
from tests.fixtures.class_runner import ClassRunner
from tests.support.client import BASE, RUNTIME, Browser
from tests.support.reporting import report_path

classes = preview.classes
REPORT = report_path("preview-close-plain-live.json")
CASES = tuple(f"CLOSE-LIVE-0{number}" for number in range(1, 7))
METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")
RUNTIME_PATHS = sorted(
    "/" + found
    for found in re.findall(
        r'"(internal/runtime/[^"]+)"',
        (
            classes.REPO
            / "components/control-plane/model_registry/runtime_urls.py"
        ).read_text(),
    )
)
# Run inside the app container, where the callback key is a file: every runtime
# path on the plain port, with and without that key. Only statuses come out.
MATRIX = """
import http.client, json
key = open("/installed/callback-key").read().strip()
found = []
for path in PATHS:
    for method in METHODS:
        for headers in ({}, {"X-Keeplane-Gateway-Credential": key},
                        {"X-Keeplane-Gateway-Credential": key,
                         "Authorization": "Bearer " + key,
                         "Content-Type": "application/json"}):
            connection = http.client.HTTPConnection("127.0.0.1", 3000, timeout=20)
            connection.request(method, path, headers=headers)
            found.append(connection.getresponse().status)
            connection.close()
print(json.dumps(found))
"""
# The gateway's own check of a model's setup, on the TLS port: it takes the
# runtime key and the callback key. The offered callback key arrives on standard
# input, never as an argument or a variable.
OFFERED = """
import http.client, json, ssl, sys
key = sys.stdin.read().strip()
runtime = open("/run/secrets/gateway-runtime-key").read().strip()
context = ssl._create_unverified_context()
connection = http.client.HTTPSConnection("127.0.0.1", 3443, timeout=20, context=context)
body = json.dumps({"model_id": MODEL, "definition_fingerprint": "0" * 64})
connection.request("POST", "/internal/runtime/installed/operator-validation",
                   body=body, headers={
    "Authorization": "Bearer " + runtime, "X-Keeplane-Installed-Runtime": "operator",
    "X-Keeplane-Gateway-Credential": key, "Content-Type": "application/json"})
print(connection.getresponse().status)
"""


def callback_key():
    """Read for comparison only: never printed, reported or asserted on."""
    return link.inside(
        "app", "print(open('/installed/callback-key').read())"
    ).strip()


def offered(key, model):
    result = subprocess.run(
        [
            "docker", "compose", "--env-file", str(RUNTIME / ".env"),
            "-f", str(classes.REPO / "compose.yaml"),
            "-f", str(classes.REPO / "deploy/local/runtime.yaml"),
            "exec", "-T", "app", "python", "-c", f"MODEL = {model!r}\n" + OFFERED,
        ],  # fmt: skip
        cwd=classes.REPO,
        env=classes.environment(),
        input=key,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, "asking the TLS port failed"
    return int(result.stdout.strip())


def matrix():
    script = f"PATHS = {RUNTIME_PATHS!r}\nMETHODS = {METHODS!r}\n" + MATRIX
    return json.loads(link.inside("app", script))


def up(*options):
    port = BASE.rsplit(":", 1)[1].strip("/")
    return subprocess.run(
        [
            sys.executable,
            str(classes.REPO / "deploy/local/up.py"),
            "--port",
            port,
            "--runtime-port",
            str(classes.RUNTIME_PORT),
            *options,
        ],
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )


def run_cases():
    suffix = uuid.uuid4().hex[:8]
    runner_model, own_model = "close-runner-" + suffix, "close-own-" + suffix
    upstream, developer_name = "close-upstream-" + suffix, "close-live-" + suffix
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

    def signed_in():
        browser = Browser()
        assert browser.login("first-admin", password)[0] == 200
        return browser

    def asked(token):
        before = journey.key_calls(journey.cloud_state(journey.PREVIEW)[0], key)[0]
        statuses = [
            preview.guarded(token, project, model)[0]
            for model in (runner_model, own_model)
        ]
        after = journey.key_calls(journey.cloud_state(journey.PREVIEW)[0], key)[0]
        return statuses, after - before

    def shown():
        _, view, _ = signed_in().fetch("/api/gateway-link?fresh=1")
        return {name: view.get(name) for name in ("state", "plain_port")}

    with ClassRunner([upstream], port=classes.RUNNER_PORT):
        try:
            assert admin.login("first-admin", password)[0] == 200
            state["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            if state["mode"]:
                assert admin.fetch(
                    "/api/data-classes/mode", {"enabled": False}, method="PUT"
                )[0] == 200
            _, listing, _ = admin.fetch("/api/models")
            count = state["count"] = sum(
                bool(row.get("approved")) for row in listing.get("models", [])
            )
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
            assert developer.fetch(
                "/api/runtime/projects",
                {"project_id": project, "name": "Close live " + suffix},
                method="POST",
                csrf=False,
                headers=bearer,
            )[0] == 200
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
                assert admin.fetch("/api/models", payload, method="POST")[0] == 200
                state["models"].append(payload["name"])
            assert preview.wait_for_report(
                preview.settled(count + 2), timeout=link.ENROLL_TIMEOUT
            ), "the model enroller did not settle before the cases"
            journey.mark_key(journey.PREVIEW, key, "accepted")
            assert developer.fetch(
                "/api/runtime/provider-keys",
                {"model_id": own_model, "key": key},
                method="PUT",
                csrf=False,
                headers=bearer,
            )[0] == 200

            # 01: before, the plain port answers the gateway's paths.
            statuses, before = matrix(), shown()
            old = callback_key()
            record(
                "CLOSE-LIVE-01",
                any(status != 404 for status in statuses)
                and before["plain_port"] == "open"
                and offered(old, runner_model) == 200,
                {"not_404": sum(s != 404 for s in statuses), "view": before},
            )

            # 02: closed, every one of those requests is not found.
            closed = up("--close-plain-port")
            settled = preview.wait_for_report(
                preview.settled(count + 2), timeout=link.ENROLL_TIMEOUT
            )
            statuses, view = matrix(), shown()
            record(
                "CLOSE-LIVE-02",
                closed.returncode == 0
                and "Port 3000 answers none" in closed.stdout
                and set(statuses) == {404}
                and view == {"state": "ok", "plain_port": "closed"},
                {
                    "up_exit": closed.returncode,
                    "requests": len(statuses),
                    "statuses": sorted(set(statuses)),
                    "view": view,
                },
            )

            # 03: the gateway's three calls go over TLS and developers are served.
            hosts, secured = link.callbacks()
            answers, used = asked(token)
            record(
                "CLOSE-LIVE-03",
                settled
                and set(hosts) == {"app:3443"}
                and secured == len(hosts)
                and answers == [200, 200]
                and used == 1,
                {"calls": sorted(set(hosts)), "statuses": answers, "own_key": used},
            )

            # 04: the key from before is refused, the new one is not.
            new = callback_key()
            old_status = offered(old, runner_model)
            new_status = offered(new, runner_model)
            record(
                "CLOSE-LIVE-04",
                new != old and (old_status, new_status) == (403, 200),
                {"changed": new != old, "old": old_status, "new": new_status},
            )

            # 05: a start without the option keeps the port closed.
            again = up()
            settled = preview.wait_for_report(
                preview.settled(count + 2), timeout=link.ENROLL_TIMEOUT
            )
            statuses, view = matrix(), shown()
            answers, _ = asked(token)
            record(
                "CLOSE-LIVE-05",
                again.returncode == 0
                and settled
                and set(statuses) == {404}
                and view == {"state": "ok", "plain_port": "closed"}
                and offered(new, runner_model) == 403
                and answers == [200, 200],
                {
                    "up_exit": again.returncode,
                    "statuses": sorted(set(statuses)),
                    "view": view,
                    "answers": answers,
                },
            )

            # 06: with the port closed, sign-in and sign-out still work: an
            # admin's in the browser and the command line's device sign-in.
            with tempfile.TemporaryDirectory() as folder:
                folder = Path(folder)
                profile = folder / "profile"
                cli = preview.Cli(folder, developer_name, developer_password)
                code, approved, *_ = cli.device_login(profile)
                who = cli.run("whoami", "--profile", str(profile))
                out = cli.run("logout", "--profile", str(profile))
            browser = signed_in()
            signed_out = browser.fetch("/sign-out", method="POST")[0]
            after = browser.fetch("/api/identity")[0]
            record(
                "CLOSE-LIVE-06",
                code == 0
                and approved
                and who[0] == 0
                and developer_name in who[1]
                and out[0] == 0
                and signed_out == 200
                and after == 401,
                {
                    "device_login": code,
                    "approved": approved,
                    "whoami": who[0],
                    "logout": out[0],
                    "admin_sign_out": signed_out,
                    "after": after,
                },
            )
        finally:
            link.restore(password, state, failures)
    report = {
        "failed": sum(case["verdict"] == "fail" for case in cases),
        "cleanup": "complete" if not failures else failures,
        "cases": cases,
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return report


def test_preview_close_plain_live():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
