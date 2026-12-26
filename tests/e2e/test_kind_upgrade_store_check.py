"""The upgrade check on Kubernetes: UPG-04 to UPG-06, UPG-08, UPG-10 and UPG-11.

Runs against the protected developer release that
``deploy/local/kind_protected.py`` installs on the kind cluster, after
test_kind_upgrade_rollback.py. UPG-08 runs first, while nothing is stored: a
listed runner address the gateway would refuse must stop ``helm upgrade``.
UPG-04 and UPG-05 put a stored row the gateway's
admin limit would not accept in the gateway's database: ``helm upgrade`` must
stop before it changes anything, and succeed once the row is removed with the
recovery guide's Kubernetes steps, whose commands are read from
docs/guide/gateway-recovery.md and run as written. UPG-10 removes, with the same
steps, a stored row that has cut every copy off. UPG-11 replaces both gateway
keys with the steps of docs/guide/gateway-configuration.md, run as written
except the values it adds, which are written here. UPG-06 installs the release
of a commit from before the admin limit and upgrades it to this one.
See kubernetes-upgrade-cases.md.

``KEEPLANE_UPGRADE_CHART`` and ``KEEPLANE_UPGRADE_APP_IMAGE`` name this
release (default chart: the repository's; default image: the running one).
``KEEPLANE_PRELIMIT_CHART`` and ``KEEPLANE_PRELIMIT_APP_IMAGE`` name the chart
folder and the image by digest built from a commit from before the admin limit;
UPG-06 needs both. It reinstalls the release, so it deletes its namespace. It
refuses any Kubernetes context but kind-keeplane and never prints a key or a
token.
"""

import base64
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from components.cli import project_identity
from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_rollback as upgrade
from tests.support.client import RUNTIME, Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.kubernetes]

REPORT = report_path("kind-upgrade-store-check.json")
CASES = ("UPG-08", "UPG-04", "UPG-05", "UPG-10", "UPG-11", "UPG-06")
ROOT = Path(__file__).resolve().parents[2]
NAMESPACE = protected.NAMESPACE
RELEASE = upgrade.RELEASE
COPIES = protected.COPIES
CHECK_JOB = RELEASE + "-gateway-store-check"
UPSTREAM = "gpt-5-mini"
ANSWER = (200, "mock cloud answer")
# A second listed runner address: a change that restarts the app and, through
# the new trusted base, every gateway copy.
CHANGED_RUNNERS = "http://qwen:8080,http://second-runner:8080"
PINS = ["accessLog", "connect", "http", "networkAuthorization"]
GUIDE = ROOT / "docs/guide/gateway-recovery.md"
CONFIG_GUIDE = ROOT / "docs/guide/gateway-configuration.md"
ACCOUNTS_GUIDE = ROOT / "docs/guide/postgres-accounts.md"
# A provider model name the fixture serves that the session's model has not.
SECOND_UPSTREAM = protected.OWN_UPSTREAM
NEXT_CHECKS = ("admin_key_next", "runtime_key_next")
# The store check's own last line, when it refuses one row.
ONE_REFUSED = "CommandError: 1 stored row would not be accepted"

# Run in the app container with its gateway address and admin key. It prints
# what each copy has loaded: whether it carries an admin rule, the pinned
# setting names and, on this release, whether rule and pins are this install's.
LOADED = """
import json, os, pathlib, sys, urllib.request
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
found = []
for url in json.loads(sys.argv[1]):
    request = urllib.request.Request(url + '/api/config',
        headers={'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(request, timeout=10) as response:
        config = json.load(response)
    rules = ((config.get('ui') or {}).get('policies') or {}).get('authorization')
    seen = {'rule': bool(rules), 'pins': sorted(config.get('frontendPolicies') or {})}
    if sys.argv[2] == 'exact':
        os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
        import django; django.setup()
        from common.api import MODEL_GATEWAY as gateway
        try:
            gateway.require_admin_limit(config)
            seen['exact'] = True
        except ValueError:
            seen['exact'] = False
    found.append(seen)
print(json.dumps(found))
"""

# One protected model call to each copy, from the app container. The sign-in
# arrives on standard input.
CALL_COPIES = """
import json, sys, urllib.error, urllib.request
given = json.load(sys.stdin)
body = json.dumps({'model': given['model'], 'max_tokens': 8,
    'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
found = []
for url in given['urls']:
    request = urllib.request.Request(url + '/v1/chat/completions', body,
        {'Content-Type': 'application/json', 'X-Keeplane-Project-ID': given['project'],
         'Authorization': 'Bearer ' + given['token']})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, answer = response.status, json.load(response)['choices'][0]['message']['content']
    except urllib.error.HTTPError as error:
        status, answer = error.code, None
    except OSError:
        status, answer = None, None
    found.append([status, answer])
print(json.dumps(found))
"""


# Run in the app container: each address's status for /api/config with the key
# given on standard input, or the app's own. None where nothing answers.
ADMIN = """
import json, os, pathlib, sys, urllib.error, urllib.request
given = json.load(sys.stdin)
key = given['key'] or pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
found = []
for url in given['urls']:
    request = urllib.request.Request(url + '/api/config',
        headers={'Authorization': 'Bearer ' + key})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            found.append(response.status)
    except urllib.error.HTTPError as error:
        found.append(error.code)
    except OSError:
        found.append(None)
print(json.dumps(found))
"""


def kubectl(*args, data=None, timeout=120, check=True):
    result = protected.kubectl("-n", NAMESPACE, *args, data=data, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"kubectl {args[0]} {args[1]} failed")
    return result


def in_app(script, *args, data=None):
    result = kubectl(
        "exec", "-i", "deploy/" + RELEASE + "-app", "-c", "app", "--",
        "python", "-c", script, *args, data=data,
    )  # fmt: skip
    return json.loads(result.stdout.splitlines()[-1])


def copy_urls(port):
    return [
        f"http://{copy}.{RELEASE}-gateway-copies.{NAMESPACE}.svc:{port}"
        for copy in COPIES
    ]


def loaded(mode="exact"):
    return in_app(LOADED, json.dumps(copy_urls(4000)), mode)


def limited(copies):
    wanted = {"rule": True, "pins": PINS, "exact": True}
    return copies == [wanted] * len(COPIES)


def database(statement):
    """One statement on the gateway's database, on standard input."""
    return kubectl(
        "exec", "-i", "deploy/postgres", "--", "psql", "-X", "-A", "-t",
        "-v", "ON_ERROR_STOP=1", "-U", "keeplane", "-d", "keeplane",
        data=statement,
    ).stdout.strip()  # fmt: skip


def pods():
    """Each running app and gateway pod: its identity and its containers'
    restarts."""
    found = {}
    for pod in json.loads(kubectl("get", "pods", "-o", "json").stdout)["items"]:
        name = pod["metadata"]["name"]
        if pod["metadata"].get("deletionTimestamp"):
            continue
        if name in COPIES or pod["metadata"].get("labels", {}).get("app") == (
            RELEASE + "-app"
        ):
            restarts = sum(
                item["restartCount"]
                for item in pod["status"].get("containerStatuses", [])
            )
            found[name] = (pod["metadata"]["uid"], restarts)
    return found


def app_digests():
    """The image digest each running app pod's app container has."""
    found = set()
    for pod in json.loads(
        kubectl("get", "pods", "-l", f"app={RELEASE}-app", "-o", "json").stdout
    )["items"]:
        if not pod["metadata"].get("deletionTimestamp"):
            for status in pod["status"].get("containerStatuses", []):
                if status["name"] == "app":
                    found.add(status["imageID"].rsplit("@", 1)[-1])
    return found


def recreated(before, after):
    """True when no app or gateway pod from `before` is still there."""
    return bool(before) and not {uid for uid, _ in before.values()} & {
        uid for uid, _ in after.values()
    }


def release_values(*extra):
    return json.loads(
        upgrade.helm("get", "values", RELEASE, *extra, "--output", "json")
    )


def upgrade_release(chart, image, runners=None, values=None):
    """`helm upgrade` with the release's own values, or those given:
    (exit code, stderr, seconds)."""
    values = copy.deepcopy(values) if values else release_values()
    values["app"]["image"] = image
    if runners:
        values["app"]["runnerUrls"] = runners
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "values.json"
        path.write_text(json.dumps(values))
        path.chmod(0o600)
        began = time.monotonic()
        result = subprocess.run(
            [
                upgrade.HELM, "--kubeconfig", protected.KUBECONFIG,
                "--namespace", NAMESPACE, "upgrade", RELEASE, chart,
                "-f", str(path), "--wait", "--timeout", "480s",
            ],
            capture_output=True, text=True, timeout=600, cwd=ROOT, check=False,
        )  # fmt: skip
    return result.returncode, result.stderr, round(time.monotonic() - began)


class Calls:
    """A protected model call through the public address, once a second."""

    def __init__(self, session):
        self.session, self.seen, self.stopped = session, [], threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stopped.is_set():
            began = time.monotonic()
            answer = self.session.call()
            self.seen.append((began, time.monotonic(), answer == ANSWER, answer[0]))
            self.stopped.wait(1)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *error):
        self.stopped.set()
        self.thread.join(timeout=90)

    def report(self):
        """How long calls went unanswered: each run of calls without an answer,
        from the first one's start to the next answered call's end."""
        gaps, since, last = [], None, None
        for began, ended, answered, _ in self.seen:
            last = ended
            if not answered:
                since = began if since is None else since
            elif since is not None:
                gaps.append(round(ended - since, 1))
                since = None
        if since is not None:
            gaps.append(round(last - since, 1))
        return {
            "calls": len(self.seen),
            "unanswered_calls": sum(not row[2] for row in self.seen),
            "unanswered_seconds": round(sum(gaps), 1),
            "longest_seconds": max(gaps, default=0),
            "statuses": sorted({str(row[3]) for row in self.seen}),
        }


class Session:
    """One model on the shared key and one signed-in developer to call it.

    Failures here leave as a RuntimeError with no inner frames, so a test
    report never prints a password, key or sign-in passed to one of them.
    """

    def __init__(self, folder):
        try:
            self.set_up(folder)
        except Exception as error:  # noqa: BLE001 - re-raised without frames.
            step = error.__traceback__.tb_next
            line = step.tb_lineno if step else 0
            raise RuntimeError(
                f"Setting up the model and developer failed at line {line}: "
                f"{type(error).__name__}"
            ) from None

    def set_up(self, folder):
        suffix = uuid.uuid4().hex[:8]
        self.model, name = "kupg-" + suffix, "kupg-dev-" + suffix
        password = uuid.uuid4().hex + uuid.uuid4().hex
        self.admin_password = (RUNTIME / "first-admin-password").read_text().strip()
        self.admin = Browser(protected.BASE)
        self.state = {"users": [], "models": []}
        if self.admin.login("first-admin", self.admin_password)[0] != 200:
            raise RuntimeError
        status, user, _ = self.admin.fetch(
            "/api/users",
            {"username": name, "role": "developer", "password": password},
            method="POST",
        )
        if status != 201:
            raise RuntimeError
        self.state["users"].append(user["id"])
        status, _, _ = self.admin.fetch(
            "/api/models",
            {
                "name": self.model,
                "model": UPSTREAM,
                "source": "openai",
                "key_choice": "shared",
                "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip(),
                "approved_classes": ["Public"],
            },
            method="POST",
        )
        if status != 200:
            raise RuntimeError
        self.state["models"].append(self.model)
        if not protected.wait_for_enrollers(1, timeout=300):
            raise RuntimeError
        developer = protected.Developer(Path(folder) / name, name, password, None)
        code, _, approved, _, _ = developer.login()
        self.token = developer.saved().get("access_token")
        if code != 0 or not approved or not self.token:
            raise RuntimeError
        self.project = project_identity.remote_project(
            f"https://git.example.test/kupg/{suffix}.git"
        ).id
        browser = Browser(protected.BASE)
        status, _, _ = browser.fetch(
            "/api/runtime/projects",
            {"project_id": self.project, "name": "Upgrade " + suffix},
            method="POST",
            csrf=False,
            headers={"Authorization": "Bearer " + self.token},
        )
        if status != 200:
            raise RuntimeError

    def call(self):
        try:
            return protected.guarded(self.token, self.project, self.model)
        except Exception:  # noqa: BLE001 - its report would print the sign-in.
            return None, None

    def served(self, timeout=120):
        """The public address's answer, waiting for a good one."""
        deadline = time.monotonic() + timeout
        answer = self.call()
        while answer != ANSWER and time.monotonic() < deadline:
            time.sleep(2)
            answer = self.call()
        return answer

    def copies(self, urls=None, model=None):
        """Each copy's own answer."""
        given = {
            "urls": urls or copy_urls(5000),
            "token": self.token,
            "project": self.project,
            "model": model or self.model,
        }
        try:
            found = in_app(CALL_COPIES, data=json.dumps(given))
        except Exception as error:  # noqa: BLE001 - re-raised without frames.
            # The report of the failing call would print the sign-in.
            raise RuntimeError(
                f"Calling each copy failed: {type(error).__name__}"
            ) from None
        return [tuple(row) for row in found]


def check_refuses(url, row):
    """True once the store check, asked of this copy, names the row."""
    result = kubectl(
        "exec", "deploy/" + RELEASE + "-app", "-c", "app", "--",
        "env", "GATEWAY_URL=" + url, "python", "manage.py", "check_gateway_store",
        check=False,
    )  # fmt: skip
    return result.returncode != 0 and row in result.stderr


def refused_runner(chart, image, record):
    """UPG-08: a listed address the gateway would refuse, with nothing stored."""
    stored = database(
        "SELECT count(*) FROM agw_config_resources"
        " WHERE kind = 'llm.model' AND deleted_at IS NULL;"
    )
    # The rollback before this suite may still be settling.
    upgrade.rolled_out()
    before = pods()
    code, message, seconds = upgrade_release(
        chart, image, "http://qwen:8080,http://second-runner:3443"
    )
    job = json.loads(kubectl("get", "job", CHECK_JOB, "-o", "json").stdout)
    said = kubectl("logs", "job/" + CHECK_JOB).stdout
    after = pods()
    named = "app.runnerUrls" in said and "A listed http model address" in said
    record(
        "UPG-08",
        stored == "0"
        and code != 0
        and "pre-upgrade" in message
        and job.get("status", {}).get("failed") == 1
        and named
        and "second-runner" not in said
        and before == after
        and len(before) == 4,
        {
            "stored_models": stored,
            "helm_exit": code,
            "seconds": seconds,
            "job_failed": job.get("status", {}).get("failed"),
            "setting_named": named,
            "pods_unchanged": before == after,
        },
    )


def stopped_upgrade(session, chart, image, stray, record):
    """UPG-04: a stored row the limit would not accept stops the upgrade."""
    value = {
        "id": stray,
        "name": stray,
        "provider": {"custom": {"formats": [{"type": "completions"}]}},
        "params": {"model": stray, "baseUrl": "https://cloud-provider:18443/v1"},
        "requestHeaders": {"remove": ["x-a"]},
    }
    # Written past the gateway, which would refuse it. The times are copied from
    # the row Keeplane added.
    database(
        "INSERT INTO agw_config_resources (kind, id, value_json, created_at, updated_at)"
        f" SELECT 'llm.model', '{stray}', '{json.dumps(value)}', created_at, updated_at"
        f" FROM agw_config_resources WHERE kind = 'llm.model' AND id = '{session.model}';"
    )
    row = "llm.model " + stray
    deadline = time.monotonic() + 90
    while not all(check_refuses(url, row) for url in copy_urls(4000)):
        assert time.monotonic() < deadline, "Not every copy lists the stored row"
        time.sleep(2)
    served_with_row = session.served(timeout=60)
    before, history = pods(), upgrade.history()[-1]
    code, message, seconds = upgrade_release(chart, image, CHANGED_RUNNERS)
    job = json.loads(kubectl("get", "job", CHECK_JOB, "-o", "json").stdout)
    said = [
        line
        for line in kubectl("logs", "job/" + CHECK_JOB).stdout.splitlines()
        if line.strip()
    ]
    # Every line but the command's own last one names a refused row.
    named = [
        line.split(":")[0] for line in said if not line.startswith("CommandError:")
    ]
    counted = [line for line in said if line.startswith(ONE_REFUSED)]
    after = pods()
    served = session.served(timeout=60)
    copies = session.copies()
    revision = upgrade.history()[-1]
    record(
        "UPG-04",
        code != 0
        and "pre-upgrade" in message
        and job.get("status", {}).get("failed") == 1
        and named == [row]
        and len(counted) == 1
        and before == after
        and len(before) == 4
        and revision["status"] == "failed"
        and revision["revision"] == history["revision"] + 1
        and served_with_row == served == ANSWER
        and copies == [ANSWER] * len(COPIES),
        {
            "helm_exit": code,
            "seconds": seconds,
            "job_failed": job.get("status", {}).get("failed"),
            "rows_named": named,
            "counted_one": len(counted) == 1,
            "pods_unchanged": before == after,
            "revision_status": revision["status"],
            "served_with_row_stored": served_with_row[0],
            "served_after": served[0],
            "copies_after": [status for status, _ in copies],
        },
    )


def guide_commands(language, start, end, guide=GUIDE):
    """A guide's code blocks of one language between two of its headings."""
    text = guide.read_text()
    section = text[text.index(start) : text.index(end)]
    found = re.findall(
        rf"^( *)```{language}\n(.*?)^\1```", section, re.MULTILINE | re.DOTALL
    )
    return [textwrap.dedent(body).strip() for _, body in found]


def filled(command, places):
    for name, value in places.items():
        command = command.replace(f"<{name}>", value)
    assert not re.search(r"<[a-zA-Z][\w.-]*>", command), "A placeholder is not filled"
    return command


def shell(command, folder=ROOT, env=None):
    """One of the guide's commands, as an operator's shell runs it."""
    path = os.environ.get("PATH", "")
    helm_folder = Path(upgrade.HELM).parent
    if helm_folder != Path("."):
        path = f"{helm_folder}{os.pathsep}{path}"
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", command],
        env={
            **os.environ,
            "PATH": path,
            "KUBECONFIG": protected.KUBECONFIG,
            **(env or {}),
        },
        capture_output=True, text=True, timeout=400, cwd=folder, check=False,
    )  # fmt: skip
    if result.returncode:
        # The command is the guide's own text; its output is not repeated.
        raise RuntimeError("The guide's command failed: " + command.split("\n")[0])
    return result.stdout


def database_pod(script, data):
    """A shell script in the fixture database's pod: what it printed."""
    return protected.kubectl(
        "-n", NAMESPACE, "exec", "-i", "deploy/postgres", "--",
        "sh", "-c", script, data=data,
    ).stdout  # fmt: skip


def guided_removal(stray, kind="llm.model"):
    """Run the guide's PostgreSQL steps: the rows listed, then what psql said."""
    select, delete = guide_commands("sql", "## A gateway that is cut off", "### SQLite")
    values, write, connect, stop, remove, start = guide_commands(
        "sh",
        "### PostgreSQL (Kubernetes",
        "## A gateway that is not answering for another reason",
    )
    release = {"release": RELEASE, "namespace": NAMESPACE}
    # Where the guide says the database is set: the release's own values.
    shown = shell(filled(values, release))
    given = json.loads(
        upgrade.helm("get", "values", RELEASE, "--all", "--output", "json")
    )["agentgateway-standalone"]
    url = given["database"]["postgres"]["url"]
    assert url in shown, "The guide's command does not show the database URL"
    parts = re.fullmatch(
        r"postgresql://(?P<user>[^:@/]+):\$\{(?P<name>\w+)\}"
        r"@(?P<host>[^:/]+):(?P<port>\d+)/(?P<database>[^?]+)",
        url,
    )
    entry = next(row for row in given["extraEnv"] if row["name"] == parts["name"])
    secret = entry["valueFrom"]["secretKeyRef"]
    places = {
        **release,
        "database-secret": secret["name"],
        "key": secret["key"],
        "gateway.copies": str(len(COPIES)),
        **{key: parts[key] for key in ("user", "host", "port", "database")},
    }
    # psql runs in the fixture database's pod, which can reach it: the password
    # file written by the guide's command goes there on standard input. As the
    # guide says, it connects before the copies are stopped.
    first = (
        "cd /tmp && umask 077 && IFS= read -r line && "
        "printf '%s\\n' \"$line\" > gateway.pgpass\n"
        f"{filled(connect, places)}"
    )
    then = f"cd /tmp\n{filled(connect, places)}\n{filled(remove, places)}"
    statements = (
        select + "\n" + delete.replace("KIND", kind).replace("ID'", stray + "'")
    )
    with tempfile.TemporaryDirectory() as folder:
        try:
            shell(filled(write, places), folder)
            written = Path(folder) / "gateway.pgpass"
            assert written.stat().st_mode & 0o077 == 0, "Not a private file"
            connected = database_pod(first, written.read_text() + "SELECT 1;\n")
            assert "(1 row)" in connected.splitlines(), "psql did not connect"
            shell(filled(stop, places))
            said = database_pod(then, statements + "\n")
            shell(filled(remove, places), folder)
            assert not written.exists()
        except Exception as error:  # noqa: BLE001 - its report would print the password.
            raise RuntimeError(
                f"The guide's psql step failed: {type(error).__name__}"
            ) from None
    listed = [
        tuple(part.strip() for part in line.split("|"))
        for line in said.splitlines()
        if "|" in line
    ][1:]
    shell(filled(start, places))
    return listed, "DELETE 1" in said.splitlines()


def recovered_upgrade(session, chart, image, stray, record):
    """UPG-05: the guide's PostgreSQL steps remove the row; the upgrade runs."""
    listed, deleted = guided_removal(stray)
    enrolled = protected.wait_for_enrollers(1, timeout=300)
    served_before = session.served()
    before = pods()
    code, _, seconds = upgrade_release(chart, image, CHANGED_RUNNERS)
    upgrade.rolled_out()
    enrolled_again = protected.wait_for_enrollers(1, timeout=300)
    served = session.served()
    copies, running = session.copies(), loaded()
    kinds = sorted({kind for kind, _ in listed})
    record(
        "UPG-05",
        code == 0
        and ("llm.model", stray) in listed
        and deleted
        and enrolled
        and enrolled_again
        and served_before == served == ANSWER
        and recreated(before, pods())
        and upgrade.history()[-1]["status"] == "deployed"
        and copies == [ANSWER] * len(COPIES)
        and limited(running),
        {
            "kinds_listed": kinds,
            "one_row_deleted": deleted,
            "served_after_steps": served_before[0],
            "helm_exit": code,
            "seconds": seconds,
            "pods_recreated": recreated(before, pods()),
            "copies": [status for status, _ in copies],
            "limit_on_each_copy": limited(running),
        },
    )


def admin_answers(urls, key=None):
    try:
        return in_app(ADMIN, data=json.dumps({"urls": urls, "key": key}))
    except Exception as error:  # noqa: BLE001 - re-raised without frames.
        # The report of the failing call, and of this one, would print the key.
        key = None
        raise RuntimeError(f"Asking each copy failed: {type(error).__name__}") from None


def until(condition, message, timeout=240):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, message
        time.sleep(3)


def gateway_pods():
    """Each gateway copy's pod: identity, address, readiness and whether its
    gateway has been running for a while or has already restarted."""
    found = {}
    for pod in json.loads(kubectl("get", "pods", "-o", "json").stdout)["items"]:
        name = pod["metadata"]["name"]
        if name not in COPIES or pod["metadata"].get("deletionTimestamp"):
            continue
        status = pod["status"]
        gateway = next(
            (
                item
                for item in status.get("containerStatuses", [])
                if item["name"] == "agentgateway"
            ),
            {},
        )
        since = gateway.get("state", {}).get("running", {}).get("startedAt")
        running = (
            since
            and (
                datetime.now(timezone.utc)
                - datetime.fromisoformat(since.replace("Z", "+00:00"))
            ).total_seconds()
        )
        found[name] = {
            "uid": pod["metadata"]["uid"],
            "address": status.get("podIP"),
            "ready": any(
                item["type"] == "Ready" and item["status"] == "True"
                for item in status.get("conditions", [])
            ),
            "started": bool(gateway.get("restartCount") or (running or 0) > 30),
        }
    return found


def each_answer(session, pods):
    """What each copy answers at its pod's own address, which does not depend
    on the pod being ready: (admin port statuses, model call statuses)."""
    addresses = [pods[name]["address"] for name in COPIES]
    admin = admin_answers([f"http://{address}:4000" for address in addresses])
    calls = session.copies([f"http://{address}:5000" for address in addresses])
    return admin, [status for status, _ in calls]


def cut_off(session, chart, image, record):
    """UPG-10: a stored setting cuts every copy off; the guide's steps bring
    them back."""
    began = time.monotonic()
    kind, row = "frontend.policy", "connect"
    before = gateway_pods()
    reached = each_answer(session, before)
    try:
        database(
            "INSERT INTO agw_config_resources"
            " (kind, id, value_json, created_at, updated_at)"
            f" SELECT '{kind}', '{row}', '{json.dumps({'mode': 'tunnel'})}',"
            " created_at, updated_at FROM agw_config_resources"
            f" WHERE kind = 'llm.model' AND id = '{session.model}';"
        )
        kubectl("delete", "pod", *COPIES, timeout=180)
        old = {pod["uid"] for pod in before.values()}

        def none_ready():
            pods = gateway_pods()
            return sorted(pods) == sorted(COPIES) and all(
                pod["uid"] not in old
                and pod["address"]
                and pod["started"]
                and not pod["ready"]
                for pod in pods.values()
            )

        until(none_ready, "The copies are still ready")
        answered = each_answer(session, gateway_pods())
        code, message, _ = upgrade_release(chart, image)
        job = json.loads(kubectl("get", "job", CHECK_JOB, "-o", "json").stdout)
        named = (
            "'A gateway that is cut off'" in kubectl("logs", "job/" + CHECK_JOB).stdout
        )
        listed, deleted = guided_removal(row, kind)
        enrolled = protected.wait_for_enrollers(1, timeout=300)
        served = session.served()
        copies, running = session.copies(), loaded()
        check = kubectl(
            "exec", "deploy/" + RELEASE + "-app", "-c", "app", "--",
            "python", "manage.py", "check_gateway_store", check=False,
        ).returncode  # fmt: skip
    finally:
        database(
            f"DELETE FROM agw_config_resources WHERE kind = '{kind}' AND id = '{row}';"
        )
    none = [None] * len(COPIES)
    record(
        "UPG-10",
        reached == ([200] * len(COPIES), [200] * len(COPIES))
        and answered == (none, none)
        and code != 0
        and "pre-upgrade" in message
        and job.get("status", {}).get("failed") == 1
        and named
        and (kind, row) in listed
        and deleted
        and enrolled
        and served == ANSWER
        and copies == [ANSWER] * len(COPIES)
        and limited(running)
        and check == 0,
        {
            "answers_before": reached,
            "answers_while_cut_off": answered,
            "helm_exit": code,
            "job_failed": job.get("status", {}).get("failed"),
            "section_named": named,
            "row_listed": (kind, row) in listed,
            "one_row_deleted": deleted,
            "served_after_steps": served[0],
            "copies": [status for status, _ in copies],
            "limit_on_each_copy": limited(running),
            "check_exit": check,
            "case_seconds": round(time.monotonic() - began),
        },
    )


def check_credentials():
    """The report of `manage.py check_credentials`, which holds no secret."""
    result = kubectl(
        "exec", "deploy/" + RELEASE + "-app", "-c", "app", "--",
        "python", "manage.py", "check_credentials", check=False,
    )  # fmt: skip
    try:
        return json.loads(result.stdout[result.stdout.index("{") :])
    except ValueError:
        return {"passed": False, "gateway": []}


def next_keys_accepted(report):
    """The shared address and each copy accept both next keys."""
    return (
        report["passed"]
        and len(report["gateway"]) == len(COPIES) + 1
        and all(
            row.get(name) == "accepted"
            for row in report["gateway"]
            for name in NEXT_CHECKS
        )
    )


def with_next_keys(values, block, secret):
    """The release's values with the lines of the guide's step 3 added. The
    test environment has no YAML reader, so they are written here and the
    guide's block is checked for the same names."""
    kinds = ("RUNTIME", "ADMIN")
    entries = [
        {
            "name": f"GATEWAY_{kind}_KEY_HASH_NEXT",
            "valueFrom": {
                "secretKeyRef": {
                    "name": secret,
                    "key": f"{kind.lower()}-key-hash-next",
                }
            },
        }
        for kind in kinds
    ]
    references = [entry["valueFrom"]["secretKeyRef"] for entry in entries]
    assert (
        re.findall(r"- name: (\S+)", block) == [entry["name"] for entry in entries]
        and re.findall(r"^ +name: (\S+)", block, re.MULTILINE) == [secret] * 2
        and re.findall(r"^ +key: (\S+)", block, re.MULTILINE)
        == [reference["key"] for reference in references]
        and re.findall(r"keyHash: \$\{(\w+)\}", block)
        == [
            f"GATEWAY_{kind}_KEY_HASH{suffix}"
            for kind in ("ADMIN", "RUNTIME")
            for suffix in ("", "_NEXT")
        ]
    ), "The guide's step 3 does not add the names this case writes"
    loaded_now = release_values("--all")["agentgateway-standalone"]
    added = copy.deepcopy(values)
    bundled = added.setdefault("agentgateway-standalone", {})
    bundled["extraEnv"] = loaded_now["extraEnv"] + entries
    for part, kind in (("ui", "ADMIN"), ("llm", "RUNTIME")):
        key_policy = bundled.setdefault("config", {})
        for name in (part, "policies", "apiKey"):
            key_policy = key_policy.setdefault(name, {})
        key_policy["keys"] = loaded_now["config"][part]["policies"]["apiKey"][
            "keys"
        ] + [{"keyHash": "${GATEWAY_" + kind + "_KEY_HASH_NEXT}"}]
    return added


def admin_key(secret):
    data = json.loads(kubectl("get", "secret", secret, "-o", "json").stdout)["data"]
    return base64.b64decode(data["admin-key"]).decode().strip()


def replaced_keys(session, chart, image, record):
    """UPG-11: both gateway keys replaced with the guide's managed steps."""
    began = time.monotonic()
    make, add, switch, compare, current, remove = guide_commands(
        "sh", "### Managed gateway", "### Customer-run gateway", CONFIG_GUIDE
    )
    [lines] = guide_commands(
        "yaml", "### Managed gateway", "### Customer-run gateway", CONFIG_GUIDE
    )
    mounted_sha = re.search(
        r"^mounted_sha\(\) \{\n.*?^\}",
        ACCOUNTS_GUIDE.read_text(),
        re.MULTILINE | re.DOTALL,
    ).group(0)
    values = release_values()
    secret = release_values("--all")["gateway"]["keysSecret"]
    added = with_next_keys(values, lines, secret)
    urls = copy_urls(4000)
    old_key = admin_key(secret)
    old_before = admin_answers(urls, old_key)
    first = check_credentials()
    env = {"NS": NAMESPACE, "RELEASE": RELEASE}

    with tempfile.TemporaryDirectory() as folder:

        def run(command):
            return shell(filled(command, {"keys-secret": secret}), folder, env)

        def next_accepted():
            return next_keys_accepted(check_credentials())

        def app_holds_new_files():
            said = run(mounted_sha + "\n" + compare)
            rows = [line.split() for line in said.splitlines()]
            pods = [row[1:] for row in rows if row and row[0].startswith("pod/")]
            local = [row[0] for row in rows if row[1:] == ["-"]]
            return (
                len(pods) == len(COPIES)
                and len(local) == 2
                and all(pod == local for pod in pods)
            )

        with Calls(session) as calls:
            run(make)
            # Kept where the result scan reads this run's secrets.
            for kind in ("admin", "runtime"):
                kept = RUNTIME / f"rotated-gateway-{kind}-key"
                kept.touch(mode=0o600)
                kept.write_bytes((Path(folder) / f"{kind}-key-next").read_bytes())
            run(add)
            code_add, _, _ = upgrade_release(chart, image, values=added)
            until(next_accepted, "Not every address accepts the next keys", 300)
            run(switch)
            until(app_holds_new_files, "The app pods do not hold the new keys", 300)
            run(current)
            code_end, _, _ = upgrade_release(chart, image, values=values)
            run(remove)

            last = {}

            def done():
                last.update(check_credentials())
                return last["passed"] and not any(
                    name in row for row in last["gateway"] for name in NEXT_CHECKS
                )

            until(done, "The check does not pass without next keys", 300)
            old_after = admin_answers(urls, old_key)
            new_after = admin_answers(urls, admin_key(secret))
            same = all(
                first[name] == last[name] for name in ("gateway_models", "approvals")
            )

            model = session.model + "-new"
            status, _, _ = session.admin.fetch(
                "/api/models",
                {
                    "name": model,
                    "model": SECOND_UPSTREAM,
                    "source": "openai",
                    "key_choice": "shared",
                    "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip(),
                    "approved_classes": ["Public"],
                },
                method="POST",
            )
            if status == 200:
                session.state["models"].append(model)
            enrolled = status == 200 and protected.wait_for_enrollers(2, timeout=420)
            deadline = time.monotonic() + 120
            copies = session.copies(model=model)
            while copies != [ANSWER] * len(COPIES) and time.monotonic() < deadline:
                time.sleep(3)
                copies = session.copies(model=model)
    refused, accepted = [401] * len(COPIES), [200] * len(COPIES)
    record(
        "UPG-11",
        old_before == accepted
        and code_add == 0
        and code_end == 0
        and old_after == refused
        and new_after == accepted
        and first["passed"]
        and same
        and enrolled
        and copies == [ANSWER] * len(COPIES),
        {
            "old_key_before": old_before,
            "helm_exits": [code_add, code_end],
            "old_key_after": old_after,
            "new_key_after": new_after,
            "same_models_and_approvals": same,
            "model_added": status,
            "enrolled": enrolled,
            "copies": [code for code, _ in copies],
            "calls_during_replacement": calls.report(),
            "case_seconds": round(time.monotonic() - began),
        },
    )


def from_before_the_limit(folder, chart, image, old_chart, old_image, record):
    """UPG-06: a release from before the admin limit, upgraded to this one."""
    installed = subprocess.run(
        [sys.executable, "-B", str(ROOT / "deploy/local/kind_protected.py"), "install"],
        env={
            **os.environ,
            "KEEPLANE_KUBECONFIG": protected.KUBECONFIG,
            "KEEPLANE_RUNTIME_DIR": str(RUNTIME),
            "KEEPLANE_KIND_CHART": old_chart,
            "KEEPLANE_KIND_APP_IMAGE": old_image,
        },
        cwd=ROOT,
        check=False,
        timeout=1200,
    )
    assert installed.returncode == 0, "The earlier release did not install"
    protected.wait_for_gateway()
    session = Session(folder)
    old = loaded("present")
    served_before = [session.served(), *session.copies()]
    before, digests_before = pods(), app_digests()
    with Calls(session) as calls:
        time.sleep(5)
        code, _, seconds = upgrade_release(chart, image)
        upgrade.rolled_out()
        enrolled = protected.wait_for_enrollers(1, timeout=300)
        served = session.served()
        time.sleep(10)
    gap = calls.report()
    job = kubectl("get", "job", CHECK_JOB, "--ignore-not-found", "-o", "name")
    events = kubectl("get", "events", "-o", "json").stdout
    checked = any(
        event.get("involvedObject", {}).get("name") == CHECK_JOB
        and event.get("reason") == "Completed"
        for event in json.loads(events)["items"]
    )
    after, copies, running = pods(), session.copies(), loaded()
    digests_after = app_digests()
    record(
        "UPG-06",
        code == 0
        # The starting point really is the release without the limit.
        and [copy["rule"] for copy in old] == [False] * len(COPIES)
        and served_before == [ANSWER] * 3
        and digests_before == {old_image.rsplit("@", 1)[-1]}
        and digests_after == {image.rsplit("@", 1)[-1]}
        and digests_before != digests_after
        and len(before) == len(after) == 4
        # The hook passed: Helm deletes its Job only then.
        and checked
        and not job.stdout.strip()
        and recreated(before, after)
        and enrolled
        and served == ANSWER
        and copies == [ANSWER] * len(COPIES)
        and limited(running),
        {
            "before": old,
            "helm_exit": code,
            "seconds": seconds,
            "check_job_completed": checked,
            "pods_recreated": recreated(before, after),
            "pods": [len(before), len(after)],
            "app_digest_before": sorted(digests_before),
            "app_digest_after": sorted(digests_after),
            "copies_after": [status for status, _ in copies],
            "loaded_after": running,
            "calls_during_upgrade": gap,
        },
    )
    return session


def run_cases():
    context = protected.kubectl("config", "current-context").stdout.strip()
    assert context == protected.CONTEXT, "Not the kind-keeplane context"
    old_chart = os.environ.get("KEEPLANE_PRELIMIT_CHART")
    old_image = os.environ.get("KEEPLANE_PRELIMIT_APP_IMAGE")
    assert old_chart and old_image, (
        "Set KEEPLANE_PRELIMIT_CHART and KEEPLANE_PRELIMIT_APP_IMAGE"
    )
    chart = os.environ.get("KEEPLANE_UPGRADE_CHART", "deploy/helm/keeplane")
    image = (
        os.environ.get("KEEPLANE_UPGRADE_APP_IMAGE") or upgrade.app_container()["image"]
    )
    cases, failures = [], []

    def record(identifier, passed, observed):
        cases.append(
            {
                "id": identifier,
                "verdict": "pass" if passed else "fail",
                "observed": observed,
            }
        )
        print(identifier, cases[-1]["verdict"], json.dumps(observed), flush=True)

    with tempfile.TemporaryDirectory(prefix="keeplane-kupg-") as folder:
        # First, while nothing is stored.
        refused_runner(chart, image, record)
        session = Session(folder)
        stray = "kupg-stray-" + uuid.uuid4().hex[:8]
        stopped_upgrade(session, chart, image, stray, record)
        recovered_upgrade(session, chart, image, stray, record)
        cut_off(session, chart, image, record)
        replaced_keys(session, chart, image, record)
        # Reinstalls in a new namespace: nothing above is left.
        session = from_before_the_limit(
            folder, chart, image, old_chart, old_image, record
        )
        protected.restore(
            session.admin, session.admin_password, session.state, failures
        )
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": (
            "The upgrade check on Kubernetes, UPG-04 to UPG-06, UPG-08, "
            "UPG-10 and UPG-11"
        ),
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}")
    return report


def test_kind_upgrade_store_check():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
