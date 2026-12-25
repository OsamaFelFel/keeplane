"""The upgrade check on Kubernetes: UPG-04 to UPG-06 and UPG-08.

Runs against the protected developer release that
``deploy/local/kind_protected.py`` installs on the kind cluster, after
test_kind_upgrade_rollback.py. UPG-08 runs first, while nothing is stored: a
listed runner address the gateway would refuse must stop ``helm upgrade``.
UPG-04 and UPG-05 put a stored row the gateway's
admin limit would not accept in the gateway's database: ``helm upgrade`` must
stop before it changes anything, and succeed once the row is removed with the
recovery guide's Kubernetes steps, whose commands are read from
docs/guide/gateway-recovery.md and run as written. UPG-06 installs the release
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
CASES = ("UPG-08", "UPG-04", "UPG-05", "UPG-06")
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


def upgrade_release(chart, image, runners=None):
    """`helm upgrade` with the release's own values: (exit code, stderr, seconds)."""
    values = json.loads(upgrade.helm("get", "values", RELEASE, "--output", "json"))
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

    def copies(self):
        """Each copy's own answer."""
        given = {
            "urls": copy_urls(5000),
            "token": self.token,
            "project": self.project,
            "model": self.model,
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


def guide_commands(language, start, end):
    """The guide's code blocks of one language between two of its headings."""
    text = GUIDE.read_text()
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


def shell(command, folder=ROOT):
    """One of the guide's commands, as an operator's shell runs it."""
    path = os.environ.get("PATH", "")
    helm_folder = Path(upgrade.HELM).parent
    if helm_folder != Path("."):
        path = f"{helm_folder}{os.pathsep}{path}"
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", command],
        env={**os.environ, "PATH": path, "KUBECONFIG": protected.KUBECONFIG},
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


def guided_removal(stray):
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
        select + "\n" + delete.replace("KIND", "llm.model").replace("ID'", stray + "'")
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
        # Reinstalls in a new namespace: nothing above is left.
        session = from_before_the_limit(
            folder, chart, image, old_chart, old_image, record
        )
        protected.restore(
            session.admin, session.admin_password, session.state, failures
        )
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "The upgrade check on Kubernetes, UPG-04 to UPG-06 and UPG-08",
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
