"""The gateway's log and database settings on the preview.

Run against the Docker preview started by ``python3 deploy/local/up.py``. It
adds a fixture cloud model and a developer, sends marked requests through the
guarded gateway (port 5000), through the gateway inside the install (port 4000)
and through Ask, then looks for each mark in every container's log and every
table of the gateway's database. It prints which requests' marks it found,
never the text. Afterwards it removes what it created. See
preview-log-text-live-cases.md.
"""

import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from tests.e2e import test_preview_sign_in_live as preview
from tests.support import log_text
from tests.support.client import BASE, RUNTIME, Browser
from tests.support.gateway import GATEWAY_SCRIPT, RESOURCE_PATH
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only]

classes = preview.classes
REPORT = report_path("preview-log-text-live.json")
CASES = ("GLOG-LIVE-01", "GLOG-LIVE-02", "GLOG-LIVE-03")
UPSTREAM = "gpt-4.1-nano"

# Every table of the gateway's database, read in place. The marks come as an
# argument and only the labels found go out, with whether the model's name is in
# the dump, so that a dump of the wrong database would show.
SEARCH = """
import json, sqlite3, sys
marks, model = json.loads(sys.argv[1]), sys.argv[2]
with sqlite3.connect('/data/agentgateway.db', timeout=20) as db:
    text = '\\n'.join(db.iterdump())
tables = [row[0] for row in sqlite3.connect('/data/agentgateway.db').execute(
    "select name from sqlite_master where type='table'")]
print(json.dumps({'tables': len(tables), 'model_seen': model in text,
    'found': sorted(label for label, mark in marks.items() if mark in text)}))
"""


def compose(*arguments, timeout=180):
    return classes.compose(
        "--profile", "runtime", *arguments, runtime=True, timeout=timeout
    )


def from_app(urls, bodies):
    """Send bodies from inside the app container; the statuses, or []."""
    result = subprocess.run(
        ["docker", "compose", "--env-file", str(RUNTIME / ".env")]
        + ["-f", str(classes.REPO / "compose.yaml")]
        + ["-f", str(classes.REPO / "deploy/local/runtime.yaml")]
        + ["exec", "-T", "app", "python", "-c", log_text.FROM_APP],
        cwd=classes.REPO,
        env=classes.environment(),
        input=json.dumps([urls, bodies]),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return [] if result.returncode else json.loads(result.stdout.splitlines()[-1])


def send(token, project, body):
    """One request through the guarded gateway: its status, or None."""
    headers = {
        "Content-Type": "application/json",
        "X-Keeplane-Project-ID": project,
        "Authorization": "Bearer " + token,
    }
    request = Request(preview.GATEWAY, log_text.as_json(body), headers)
    try:
        with preview.DIRECT.open(request, timeout=60) as response:
            return response.status
    except HTTPError as error:
        error.close()
        return error.code
    except OSError:
        return None


def wait_until_served(token, project, model, timeout=420):
    """Until the enroller has enrolled the model and the gateway serves it."""
    deadline = time.monotonic() + timeout
    while preview.guarded(token, project, model)[0] != 200:
        if time.monotonic() >= deadline:
            raise RuntimeError("The guarded gateway did not serve the model")
        time.sleep(2)


def run_cases():
    suffix = uuid.uuid4().hex[:8]
    model, project = "glog-" + suffix, str(uuid.uuid4())
    password = (RUNTIME / "first-admin-password").read_text().strip()
    shared_key = (RUNTIME / "cloud-provider-key").read_text().strip()
    name, secret = "glog-" + suffix, uuid.uuid4().hex + uuid.uuid4().hex
    state, failures, cases = {"developer": None, "model": False}, [], []
    admin = Browser()

    def record(identifier, passed, observed):
        verdict = "pass" if passed else "fail"
        cases.append({"id": identifier, "verdict": verdict, "observed": observed})

    with tempfile.TemporaryDirectory(prefix="keeplane-glog-") as directory:
        home = Path(directory)
        cli = preview.Cli(home, name, secret)
        profile = home / "account"
        try:
            if admin.login("first-admin", password)[0] != 200:
                raise RuntimeError("The first admin could not sign in")
            status, user, _ = admin.fetch(
                "/api/users",
                {"username": name, "role": "developer", "password": secret},
                method="POST",
            )
            if status != 201:
                raise RuntimeError(f"Creating the developer returned {status}")
            state["developer"] = user["id"]
            status, result, _ = admin.fetch(
                "/api/models",
                {
                    "name": model,
                    "model": UPSTREAM,
                    "source": "openai",
                    "key_choice": "shared",
                    "shared_key": shared_key,
                    "approved_classes": ["Public"],
                },
                method="POST",
            )
            if status != 200:
                raise RuntimeError(f"Adding the model returned {status}: {result}")
            state["model"] = True
            code, allowed, _, _, _ = cli.device_login(profile)
            registered = cli.run(
                "register-project",
                "--profile",
                str(profile),
                "--project",
                project,
                "--name",
                "Gateway log live " + suffix,
            )
            if code or not allowed or registered[0]:
                raise RuntimeError("The developer could not sign in and register")
            token = preview.access_token(profile)
            wait_until_served(token, project, model)

            marks, statuses, expected = {}, {}, {}
            for label, text, body, wanted in log_text.sends(model):
                marks[label] = text
                statuses[label] = send(token, project, body)
                expected[label] = wanted
            inside = log_text.from_inside(model)
            marks.update({"inside-" + row[0]: row[1] for row in inside})
            inside_statuses = from_app(
                ["http://gateway:4000"], [row[2] for row in inside]
            )
            refused_mark, prompt = log_text.refused_prompt()
            marks["ask-refusal"] = refused_mark
            ask_status, ask_body, _ = admin.fetch(
                "/api/ask", {"model": model, "prompt": prompt}, method="POST"
            )
            record(
                "GLOG-LIVE-01",
                all(statuses[label] in expected[label] for label in expected)
                and inside_statuses == [400, 400]
                and ask_status == 400
                and refused_mark not in json.dumps(ask_body),
                {
                    "guarded": statuses,
                    "inside": inside_statuses,
                    "ask": ask_status,
                },
            )

            time.sleep(5)
            logs = compose("logs", "--no-color", "--no-log-prefix")
            gateway = compose("logs", "--no-color", "--no-log-prefix", "gateway")
            if logs.returncode or gateway.returncode:
                raise RuntimeError("The containers' logs could not be read")
            in_logs = log_text.found(marks, logs.stdout + logs.stderr)
            missing = log_text.missing_lines(gateway.stdout, model)
            record(
                "GLOG-LIVE-02",
                not in_logs and not missing,
                {"marks_in_logs": in_logs, "lines_missing": missing},
            )

            searched = compose(
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "--user",
                "65532:65532",
                "volume-init",
                "python",
                "-c",
                SEARCH,
                json.dumps(marks),
                model,
            )
            if searched.returncode:
                raise RuntimeError("The gateway's database could not be read")
            database = json.loads(searched.stdout.splitlines()[-1])
            record(
                "GLOG-LIVE-03",
                database["model_seen"] and not database["found"],
                {
                    "tables": database["tables"],
                    "model_seen": database["model_seen"],
                    "marks_in_database": database["found"],
                },
            )
        finally:
            if profile.exists() and cli.run("logout", "--profile", str(profile))[0]:
                failures.append("logout failed")
            restore(admin, model, state, failures)
    report = {
        "suite": "The gateway's log and database, preview",
        "base": BASE,
        "cases": cases,
        "cleanup": "complete" if not failures else "; ".join(failures),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    for case in cases:
        print(case["id"], case["verdict"], json.dumps(case["observed"]))
    return report


def restore(admin, model, state, failures):
    try:
        if state["model"]:
            status, _, _ = admin.fetch(
                f"/api/models/{model}/setup", {}, method="DELETE"
            )
            if status not in (200, 404):
                failures.append(f"model setup removal returned {status}")
            removed = compose(
                "exec",
                "-T",
                "app",
                "python",
                "-c",
                GATEWAY_SCRIPT,
                "DELETE",
                RESOURCE_PATH + "/" + model,
                "-",
            )
            if removed.returncode:
                failures.append("model gateway removal could not be confirmed")
        if state["developer"]:
            status, _, _ = admin.fetch(
                f"/api/users/{state['developer']}", {}, method="DELETE"
            )
            if status != 200:
                failures.append(f"developer removal returned {status}")
        admin.fetch("/sign-out", method="POST")
    except Exception as error:  # noqa: BLE001 - report an incomplete restore.
        failures.append(f"restore raised {type(error).__name__}")


def test_preview_log_text_live():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert [case["id"] for case in report["cases"] if case["verdict"] != "pass"] == []
    assert report["cleanup"] == "complete"
