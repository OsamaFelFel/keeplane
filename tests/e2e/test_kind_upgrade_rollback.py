"""Helm upgrade and going back on the protected release in kind: UPG-01 to UPG-03.

Runs against the protected developer release that ``deploy/local/kind_protected.py``
installs on the kind cluster (release ``keeplane``, namespace
``keeplane-protected``). It upgrades that release with a changed value, checks
the new revision serves and carries the change, rolls back to the first
revision and checks the revision serves again with the change gone, a
developer's protected calls answered. The plain-English cases are in
kubernetes-upgrade-cases.md.

When the upgrade changes the gateway's image, ``helm rollback`` alone does not
bring the older gateway back: the test then dumps the gateway's database before
the upgrade, rolls back without ``--wait``, stops the gateway copies, restores
the dump and starts them. The dump can hold provider keys: it is written in the
database's own pod, never leaves it and is removed there. In that case it also
sends marked requests to the upgraded release, before going back, and searches
the logs and the gateway's database for them; and after going back it upgrades
once more and checks that release again.

Two environment variables let a release run test the chart it is about to
publish: ``KEEPLANE_UPGRADE_CHART`` is the chart folder or package to upgrade to
(default: the repository's chart), and ``KEEPLANE_UPGRADE_APP_IMAGE`` the app
image by digest to run after the upgrade (default: the running one).
``KEEPLANE_UPGRADE_EXPECT_RESTORE=1`` fails a run whose upgrade keeps the
gateway's image, for a run that is there to prove the restore. The test
refuses any Kubernetes context but kind-keeplane and never prints a Secret.
"""

import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest

from tests.support.client import RUNTIME
from tests.support.kind_trial import kind_kubeconfig

ROOT = Path(__file__).resolve().parents[2]
KUBECONFIG = kind_kubeconfig()
HELM = os.environ.get("KEEPLANE_HELM_BIN", "helm")
NAMESPACE = "keeplane-protected"
RELEASE = "keeplane"
CONTEXT = "kind-keeplane"
PUBLIC_URL = "https://keeplane.kind.test"
CHANGED_CPU = "50m"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
GATEWAY = RELEASE + "-gateway"
GATEWAY_IMAGE = re.compile(r'image: "?([^"\s]*agentgateway[^"\s]*)')
# In the database pod's own filesystem.
DUMP = "/tmp/keeplane-gateway.dump"


def run(*command, timeout=600):
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=timeout, cwd=ROOT, check=False
    )
    assert result.returncode == 0, (
        f"{command[0]} {command[1]} failed: {result.stderr.strip()[-300:]}"
    )
    return result.stdout


def kubectl(*args):
    return run("kubectl", "--kubeconfig", KUBECONFIG, "-n", NAMESPACE, *args)


def helm(*args, timeout=600):
    return run(
        HELM, "--kubeconfig", KUBECONFIG, "--namespace", NAMESPACE, *args,
        timeout=timeout,
    )  # fmt: skip


def history():
    return json.loads(helm("history", RELEASE, "--output", "json"))


def app_deployment():
    return json.loads(kubectl("get", "deployment", RELEASE + "-app", "-o", "json"))


def app_container(deployment=None):
    deployment = deployment or app_deployment()
    return next(
        item
        for item in deployment["spec"]["template"]["spec"]["containers"]
        if item["name"] == "app"
    )


def ready():
    """True when the public address answers /health/ready."""
    ca = RUNTIME / "kind-protected" / "ca.pem"
    context = ssl.create_default_context(cafile=str(ca))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context)
    )
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            with opener.open(PUBLIC_URL + "/health/ready", timeout=10) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(3)
    return False


def rolled_out():
    """Wait for every Deployment and StatefulSet in the namespace to roll out."""
    names = kubectl(
        "get", "deployments,statefulsets", "-o", "name", "--no-headers"
    ).split()
    assert names, "No Deployment or StatefulSet found in " + NAMESPACE
    for name in names:
        kubectl("rollout", "status", name, "--timeout=300s")


def running_digests():
    pods = json.loads(
        kubectl("get", "pods", "-l", "app=" + RELEASE + "-app", "-o", "json")
    )
    found = set()
    for pod in pods["items"]:
        for status in pod["status"].get("containerStatuses", []):
            if status["name"] == "app":
                found.add(status["imageID"].rsplit("@", 1)[-1])
    return found


def gateway_copies():
    return json.loads(kubectl("get", "statefulset", GATEWAY, "-o", "json"))["spec"]


def running_gateway_images():
    pod = gateway_copies()["template"]["spec"]
    containers = pod["containers"] + pod.get("initContainers", [])
    return {row["image"] for row in containers if "agentgateway" in row["image"]}


def chart_gateway_images(chart, values, image):
    """The gateway images the upgrade's chart renders for the copies."""
    rendered = helm("template", RELEASE, chart, "-f", str(values),
                    "--set", "app.image=" + image)
    (copies,) = [
        document for document in rendered.split("\n---\n")
        if "\nkind: StatefulSet\n" in "\n" + document
        and f"\n  name: {GATEWAY}\n" in document
    ]
    return set(GATEWAY_IMAGE.findall(copies))


def gateway_database(values):
    """(host, user, name) of the gateway's database, which must not be the app's."""
    url = urlsplit(values["agentgateway-standalone"]["database"]["postgres"]["url"])
    name = url.path.lstrip("/")
    app = values["app"]["postgres"]
    assert (url.hostname, name) != (app["host"], app["database"]), (
        "The app uses the gateway's database: emptying it would delete its records"
    )
    return url.hostname, url.username, name


def in_database(host, *command):
    """One program in the database's pod. What it printed is not repeated: a
    failed dump or restore quotes stored rows."""
    result = subprocess.run(
        ["kubectl", "--kubeconfig", KUBECONFIG, "-n", NAMESPACE, "exec",
         "deploy/" + host, "--", *command],
        capture_output=True, timeout=300, check=False,
    )
    assert result.returncode == 0, f"{command[0]} failed: exit {result.returncode}"


def dump_gateway_database(host, user, name):
    in_database(host, "sh", "-c",
                'umask 077 && pg_dump --format=custom -U "$1" -f "$2" "$3"',
                "sh", user, DUMP, name)


def empty_gateway_database(host, user, name):
    """Stop every copy and empty the database; how many copies there were."""
    copies = gateway_copies()["replicas"]
    kubectl("scale", "statefulset/" + GATEWAY, "--replicas=0")
    for copy in range(copies):
        kubectl("wait", "--for=delete", f"pod/{GATEWAY}-{copy}", "--timeout=300s")
    server = ("-U", user, "--maintenance-db=postgres")
    in_database(host, "dropdb", "--force", *server, name)
    in_database(host, "createdb", *server, "-O", user, name)
    return copies


def restore_gateway_database(host, user, name):
    """Stop every copy, empty the database, restore the dump, start the copies."""
    copies = empty_gateway_database(host, user, name)
    in_database(host, "pg_restore", "--exit-on-error", "--single-transaction",
                "-U", user, "-d", name, DUMP)
    kubectl("scale", "statefulset/" + GATEWAY, f"--replicas={copies}")


def query(database, sql):
    """One value from the gateway's database."""
    host, user, name = database
    return kubectl("exec", "deploy/" + host, "--",
                   "psql", "-U", user, "-d", name, "-Atc", sql).strip()  # fmt: skip


def request_table(database):
    return bool(query(database, "SELECT to_regclass('request_logs')"))


def search_after_upgrade(calls, database, had_table):
    """KDEV-05's marked requests to the upgraded release, then its search of
    every pod's log, each gateway copy's among them, and of the gateway's
    database. Each run makes new marks. Also counts the request rows that
    began since now, by the database's own clock."""
    from tests.e2e import test_kind_protected as protected

    since = query(database, "SELECT now()")
    clean, observed = protected.log_text_case(
        calls.admin, calls.token, calls.project, calls.models[0]
    )
    newer = None
    # A table that was there before the upgrade must still be there: the count
    # then stops the test instead of passing.
    if had_table or request_table(database):
        newer = int(query(
            database,
            f"SELECT count(*) FROM request_logs WHERE started_at > '{since}'",
        ))  # fmt: skip
    return clean and not newer, dict(observed, request_rows_since=newer)


def add_again(calls):
    """Delete one model and add it again, calls running: whether both gateway
    copies answer for it afterwards."""
    from tests.e2e import test_kind_upgrade_store_check as store
    from tests.e2e.test_kind_app_link import model_payloads

    model = calls.models[0]
    deleted, _, _ = calls.admin.fetch(
        f"/api/models/{model}/setup", {}, method="DELETE"
    )
    added, _, _ = calls.admin.fetch(
        "/api/models", model_payloads(*calls.models)[0], method="POST"
    )
    session = SimpleNamespace(token=calls.token, project=calls.project, model=model)
    deadline = time.monotonic() + 420
    answered = False
    while added == 200 and not answered and time.monotonic() < deadline:
        time.sleep(3)
        answered = store.Session.copies(session) == [store.ANSWER] * len(store.COPIES)
    return deleted == 200 and answered, {
        "deleted": deleted,
        "added": added,
        "both_copies_answered": answered,
    }


def upgrade_forward(calls, database, chart, values, image):
    """After going back: upgrade to the newer release again. Calls are answered,
    both copies carry the admin rule and pins, a model deleted and added again
    is answered, and the marked requests leave nothing behind."""
    from tests.e2e import test_kind_upgrade_store_check as store

    had_table = request_table(database)
    mark = len(calls.rows)
    helm(
        "upgrade", RELEASE, chart, "-f", str(values), "--set", "app.image=" + image,
        "--wait", "--timeout", "480s", timeout=540,
    )  # fmt: skip
    rolled_out()
    settled = calls.settle(420)
    seen = calls.since(mark)
    guarded = settled and store.limited(store.loaded())
    readded, again = add_again(calls) if guarded else (False, None)
    settled_again = readded and calls.settle(420)
    clean, searched = (
        search_after_upgrade(calls, database, had_table)
        if settled_again else (False, None)
    )  # fmt: skip
    return clean and app_container()["image"] == image, {
        "calls": seen,
        "rule_and_pins": guarded,
        "added_again": again,
        "settled_after": settled_again,
        "search": searched,
    }


def check(results, case, passed, observed):
    results.append(
        {"id": case, "verdict": "pass" if passed else "fail", "observed": observed}
    )
    print(
        f"{case}: {'pass' if passed else 'fail'} {json.dumps(observed)}",
        file=sys.stderr,
    )


def run_cases():
    context = run("kubectl", "--kubeconfig", KUBECONFIG, "config", "current-context")
    assert context.strip() == CONTEXT, "Not the kind-keeplane context"
    # Its helpers import this module.
    from tests.e2e import test_kind_protected as protected
    from tests.e2e.test_kind_app_link import developer

    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        with tempfile.TemporaryDirectory(prefix="keeplane-upgrade-") as folder:
            calls = developer(folder)
            calls.thread.start()
            try:
                assert calls.settle(), "no protected call was answered before"
                results = upgrade_and_go_back(calls)
            finally:
                calls.stop.set()
                calls.thread.join(timeout=90)
                kept = remove_models(calls)
    # The cases that run next add the same upstream models, or need none stored.
    assert not kept, f"model removal returned {kept}"
    print(
        json.dumps(
            {"suite": "Keeplane upgrade and going back", "results": results}, indent=2
        )
    )
    return 1 if any(item["verdict"] == "fail" for item in results) else 0


def remove_models(calls):
    """Remove the two models made for the calls: the statuses of any refusal."""
    refused = []
    for model in calls.models:
        status, _, _ = calls.admin.fetch(
            f"/api/models/{model}/setup", {}, method="DELETE"
        )
        if status != 200:
            refused.append(status)
    return refused


def upgrade_and_go_back(calls):
    results = []
    before = history()[-1]
    first = before["revision"]
    start_image = app_container()["image"]
    start_cpu = app_container().get("resources", {}).get("requests", {}).get("cpu")
    chart = os.environ.get("KEEPLANE_UPGRADE_CHART", "deploy/helm/keeplane")
    target_image = os.environ.get("KEEPLANE_UPGRADE_APP_IMAGE") or start_image
    supplied = json.loads(helm("get", "values", RELEASE, "--output", "json"))
    supplied.setdefault("app", {})["image"] = target_image
    with tempfile.TemporaryDirectory() as folder:
        # The values the release already runs with, in a private file.
        path = Path(folder) / "values.json"
        path.write_text(json.dumps(supplied))
        path.chmod(0o600)
        running = running_gateway_images()
        wanted_images = chart_gateway_images(chart, path, target_image)
        assert running and wanted_images, "No gateway image was found to compare"
        changed = running != wanted_images
        assert changed or os.environ.get("KEEPLANE_UPGRADE_EXPECT_RESTORE") != "1", (
            "The upgrade keeps the gateway's image: this run would restore nothing"
        )
        database = gateway_database(supplied) if changed else None
        had_table = changed and request_table(database)
        try:
            if changed:
                dump_gateway_database(*database)
            helm(
                "upgrade", RELEASE, chart, "-f", str(path),
                "--set", "app.resources.requests.cpu=" + CHANGED_CPU,
                "--wait", "--timeout", "480s", timeout=540,
            )  # fmt: skip
            rolled_out()
            upgraded = history()[-1]
            container = app_container()
            serving = ready() and calls.settle()
            # Where the gateway's image changed: KDEV-05's marked requests and search.
            clean, searched = True, None
            if changed and serving:
                clean, searched = search_after_upgrade(calls, database, had_table)
            check(
                results, "UPG-01",
                upgraded["revision"] == first + 1
                and upgraded["status"] == "deployed"
                and container.get("resources", {}).get("requests", {}).get("cpu") == CHANGED_CPU
                and container["image"] == target_image
                and serving
                and clean,
                {"revision": upgraded["revision"], "status": upgraded["status"],
                 "search": searched},
            )  # fmt: skip
            # A release run names the image it pushed: every app pod must run exactly
            # that digest. Otherwise the pods only have to agree with each other.
            digests = running_digests()
            pushed = os.environ.get("KEEPLANE_UPGRADE_APP_IMAGE")
            wanted = {DIGEST.search(pushed).group(0)} if pushed else digests
            check(
                results,
                "UPG-02",
                bool(digests) and digests == wanted and len(digests) == 1,
                {"digests": sorted(digests)},
            )
            mark = len(calls.rows)
            if changed:
                helm("rollback", RELEASE, str(first))
                restore_gateway_database(*database)
            else:
                helm("rollback", RELEASE, str(first), "--wait", "--timeout", "480s",
                     timeout=540)
            rolled_out()
            answered = calls.settle(420)
            restored = history()[-1]
            container = app_container()
            since_going_back = calls.since(mark)
            back_ready, back_images = ready(), running_gateway_images()
            back_image, back_cpu = (
                container["image"],
                container.get("resources", {}).get("requests", {}).get("cpu"),
            )
            # Where the gateway's image changed: and forward once more.
            forward_ok, forward = True, None
            if changed and answered:
                forward_ok, forward = upgrade_forward(
                    calls, database, chart, path, target_image
                )
            check(
                results, "UPG-03",
                restored["revision"] == first + 2
                and restored["status"] == "deployed"
                and f"Rollback to {first}" in restored["description"]
                and back_image == start_image
                and back_cpu == start_cpu
                and back_ready
                and back_images == running
                and answered
                and forward_ok,
                {"revision": restored["revision"], "status": restored["status"],
                 "gateway_image_changed": changed, "gateway_database_restored": changed,
                 "calls": since_going_back, "forward_again": forward},
            )  # fmt: skip
        finally:
            if changed:
                in_database(database[0], "rm", "-f", DUMP)
    return results


if __name__ == "__main__":
    sys.exit(run_cases())


def test_kind_upgrade_rollback(monkeypatch, report_file, request, capsys):
    monkeypatch.setattr("sys.argv", [__file__])
    assert run_cases() in (None, 0)
    from tests.support.cases import verify_cases

    output = capsys.readouterr()
    print(output.out, end="")
    verify_cases(__file__, output.out, globals().get("REPORT", report_file))


pytestmark = [pytest.mark.kubernetes]
