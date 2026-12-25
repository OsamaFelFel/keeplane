"""The TLS link from the managed gateway to the app on kind: KTLS-01 to KTLS-11.

Runs against the protected developer release on the kind cluster (release
``keeplane``, namespace ``keeplane-protected``), which it installs again from
the last released chart. A developer's protected calls, on the shared key and on
their own key, run all the way through. Cases in kubernetes-app-link-cases.md.

It needs, as image-by-digest and chart folder or package:
``KEEPLANE_UPGRADE_CHART`` and ``KEEPLANE_UPGRADE_APP_IMAGE`` (this revision),
``KEEPLANE_RELEASED_CHART`` and ``KEEPLANE_RELEASED_APP_IMAGE`` (the last
release) and ``KEEPLANE_MAIN_CHART`` and ``KEEPLANE_MAIN_APP_IMAGE`` (main
before the link's chart values). It refuses any context but kind-keeplane and
never prints a key.
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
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

ROOT = upgrade.ROOT
REPORT = report_path("kind-app-link.json")
CASES = tuple(f"KTLS-{number:02d}" for number in range(1, 12))
COPIES = protected.COPIES
SECRET = "keeplane-app-tls"
SERVICE = "keeplane-app-tls"
HOST = f"{SERVICE}.keeplane-protected.svc"
CA = RUNTIME / "kind-protected/app-link/ca.pem"
POLICIES = {
    "gatewayIngressEnabled": True,
    "appIngressEnabled": True,
    "publicEntry": {
        "namespaceSelector": {"kubernetes.io/metadata.name": "ingress-nginx"},
    },
    "egressEnabled": True,
    "egress": {
        "modelEndpoints": [
            {"podSelector": {"app": "cloud-provider"}, "ports": [443, 18443]},
        ],
        "postgres": [{"podSelector": {"app": "db"}, "ports": [5432]}],
        "gatewayDatabase": [{"podSelector": {"app": "postgres"}, "ports": [5432]}],
    },
}

# TCP connections to this app pod by local port, from the given addresses.
CONNECTIONS = """
import json, os, sys
given = set(json.loads(sys.argv[1]))
found = {3000: 0, 3443: 0}
for table in ('/proc/net/tcp', '/proc/net/tcp6'):
    if not os.path.exists(table):  # no IPv6 on this node
        continue
    for line in open(table).read().splitlines()[1:]:
        local, remote = line.split()[1:3]
        port = int(local.rsplit(':', 1)[1], 16)
        word = remote.rsplit(':', 1)[0][-8:]
        address = '.'.join(str(int(word[i:i + 2], 16)) for i in (6, 4, 2, 0))
        if port in found and address in given:
            found[port] += 1
print(json.dumps(found))
"""
SERVED = """
import hashlib, ssl
pem = ssl.get_server_certificate(('127.0.0.1', 3443), timeout=5)
print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest())
"""
# Stops or continues the TLS server's processes in an app container.
SIGNAL = """
import os, signal, sys
found = 0
for entry in os.listdir('/proc'):
    if entry.isdigit() and int(entry) != os.getpid():
        try:
            command = open(f'/proc/{entry}/cmdline', 'rb').read()
        except OSError:
            continue
        if b'config.tls_wsgi' in command:
            os.kill(int(entry), getattr(signal, sys.argv[1]))
            found += 1
print(found)
"""
REACH = """
import socket, sys
try:
    socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=5).close()
    print('reached')
except OSError:
    print('blocked')
"""


def kubectl(*args, **options):
    result = protected.kubectl("-n", upgrade.NAMESPACE, *args, **options)
    assert result.returncode == 0, f"kubectl {args[0]} failed: {result.stderr[-300:]}"
    return result.stdout


def pods(selector):
    found = json.loads(kubectl("get", "pods", "-l", selector, "-o", "json"))["items"]
    return [pod for pod in found if not pod["metadata"].get("deletionTimestamp")]


def app_pods():
    return pods("app=keeplane-app")


def ready(pod):
    return any(
        row["type"] == "Ready" and row["status"] == "True"
        for row in pod["status"].get("conditions", [])
    )


def in_pod(pod, container, script, *args):
    return kubectl(
        "exec", pod, "-c", container, "--", "python", "-c", script, *args
    ).strip()


def copy_addresses():
    return [
        kubectl("get", "pod", copy, "-o", "jsonpath={.status.podIP}").strip()
        for copy in COPIES
    ]


def connections():
    """For each gateway copy, its connections to the app's two ports."""
    addresses, names = copy_addresses(), [p["metadata"]["name"] for p in app_pods()]
    totals = {copy: {"3000": 0, "3443": 0} for copy in COPIES}
    # The most seen at once: a connection is open only while calls need it.
    for _ in range(5):
        for copy, address in zip(COPIES, addresses):
            found = {"3000": 0, "3443": 0}
            for name in names:
                row = json.loads(
                    in_pod(name, "app", CONNECTIONS, json.dumps([address]))
                )
                for port, count in row.items():
                    found[port] += count
            totals[copy] = {
                port: max(count, found[port]) for port, count in totals[copy].items()
            }
        time.sleep(1)
    return totals


def restarts():
    return {
        pod["metadata"]["name"]: sum(
            row["restartCount"] for row in pod["status"].get("containerStatuses", [])
        )
        for pod in pods("app.kubernetes.io/name=agentgateway-standalone")
    }


def callbacks(copy):
    """The addresses this copy's guard calls the app at."""
    guard = json.loads(
        in_pod(copy, "model-enroller",
               "print(open('/installed/gateway.json').read())")
    )
    found = set()

    def walk(value):
        if isinstance(value, dict):
            host = value.get("host")
            if isinstance(host, str) and "-app" in host:
                found.add((host, "backendTLS" in json.dumps(value)))
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(guard)
    return found


def rollouts():
    kubectl("rollout", "status", "deployment/keeplane-app", "--timeout=420s", timeout=440)
    kubectl("rollout", "status", "statefulset/keeplane-gateway", "--timeout=420s",
            timeout=440)


def helm_arguments(chart, image, link=None, extra=None):
    values = Path(tempfile.mkstemp(suffix=".json")[1])
    content = {"app": {"image": image, "pullPolicy": "IfNotPresent"}}
    if link is not None:
        content["gatewayLink"] = {
            "certificateSecret": SECRET, "ca": CA.read_text(), "gatewayCalls": link,
        }
    content.update(extra or {})
    values.write_text(json.dumps(content))
    return ["upgrade", upgrade.RELEASE, chart,
            "-f", "deploy/local/protected-values.yaml", "-f", str(values)]


def helm_upgrade(chart, image, link=None, extra=None):
    upgrade.helm(
        *helm_arguments(chart, image, link, extra), "--wait", "--timeout", "480s",
        timeout=540,
    )
    rollouts()


def try_helm_upgrade(chart, image, link):
    command = [upgrade.HELM, "--kubeconfig", upgrade.KUBECONFIG, "--namespace",
               upgrade.NAMESPACE, *helm_arguments(chart, image, link)]
    return subprocess.run(command, capture_output=True, text=True, timeout=120,
                          cwd=ROOT, check=False)


def revision():
    return upgrade.history()[-1]["revision"]


class Calls:
    """One protected call after another, in the background."""

    def __init__(self, token, project, models):
        self.token, self.project, self.models = token, project, models
        self.rows, self.stop = [], threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def one(self, model):
        status, answer = protected.guarded(self.token, self.project, model)
        return status == 200 and answer == "mock cloud answer", status

    def run(self):
        count = 0
        while not self.stop.is_set():
            started = time.monotonic()
            good, status = self.one(self.models[count % len(self.models)])
            self.rows.append((started, good, status))
            count += 1
            self.stop.wait(0.3)

    def since(self, mark):
        rows = self.rows[mark:]
        bad = [row for row in rows if not row[1]]
        longest, first = 0.0, None
        for started, good, _ in rows:
            if good:
                first = None
            else:
                first = first if first is not None else started
                longest = max(longest, started - first)
        return {
            "calls": len(rows), "refused": len(bad),
            "statuses": sorted({str(row[2]) for row in bad}),
            "longest_refused_seconds": round(longest, 1),
        }

    def settle(self, timeout=240):
        """Wait until both models answer ten times in a row."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            mark = len(self.rows)
            while len(self.rows) < mark + 10 and time.monotonic() < deadline:
                time.sleep(0.5)
            if len(self.rows) >= mark + 10 and all(r[1] for r in self.rows[mark:]):
                return True
        return False


def step(calls, action):
    """Do one change with calls running; what they saw, and whether all settled."""
    mark = len(calls.rows)
    started = time.monotonic()
    action()
    settled = calls.settle()
    seen = calls.since(mark)
    seen["seconds"] = round(time.monotonic() - started)
    return settled, seen


def install_released(chart, image):
    command = [sys.executable, "-B", "deploy/local/kind_protected.py", "install"]
    environment = {
        **os.environ,
        "KEEPLANE_KUBECONFIG": upgrade.KUBECONFIG,
        "KEEPLANE_RUNTIME_DIR": str(RUNTIME),
        "KEEPLANE_HELM_BIN": upgrade.HELM,
        "KEEPLANE_KIND_CHART": chart,
        "KEEPLANE_KIND_APP_IMAGE": image,
    }
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                            text=True, timeout=900, check=False)
    assert result.returncode == 0, result.stderr[-600:]


def make_secret():
    command = [sys.executable, "-B", "deploy/local/kind_protected.py", "link"]
    environment = {
        **os.environ,
        "KEEPLANE_KUBECONFIG": upgrade.KUBECONFIG,
        "KEEPLANE_RUNTIME_DIR": str(RUNTIME),
    }
    result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True,
                            text=True, timeout=180, check=False)
    assert result.returncode == 0, result.stderr[-600:]


def model_payloads(shared_model, own_model):
    """What an admin enters for the two models: one shared key, one own key."""
    shared_key = (RUNTIME / "cloud-provider-key").read_text().strip()
    return (
        {"name": shared_model, "model": protected.SHARED_UPSTREAM, "source": "openai",
         "key_choice": "shared", "shared_key": shared_key,
         "approved_classes": ["Public"]},
        {"name": own_model, "model": protected.OWN_UPSTREAM, "source": "openai",
         "key_choice": "personal", "approved_classes": ["Public"]},
    )


def developer(folder):
    """An admin, two models and a signed-in developer; the running calls."""
    # An install has just returned: not yet a judged call.
    protected.wait_for_gateway()
    suffix = uuid.uuid4().hex[:8]
    shared_model, own_model = "ktls-shared-" + suffix, "ktls-own-" + suffix
    admin = Browser(protected.BASE)
    password = (RUNTIME / "first-admin-password").read_text().strip()
    assert admin.login("first-admin", password)[0] == 200
    name, secret = "ktls-" + suffix, uuid.uuid4().hex * 2
    status, _, _ = admin.fetch(
        "/api/users", {"username": name, "role": "developer", "password": secret},
        method="POST",
    )
    assert status == 201, status
    for payload in model_payloads(shared_model, own_model):
        status, result, _ = admin.fetch("/api/models", payload, method="POST")
        assert status == 200, (status, result)
    assert protected.wait_for_enrollers(2, timeout=300), "the models were not enrolled"
    remote = f"https://git.example.test/ktls/sample-{suffix}.git"
    project = project_identity.remote_project(remote).id
    person = protected.Developer(Path(folder) / "home", name, secret, None)
    repository = protected.journey.sample_repo(Path(folder) / "sample", remote)
    assert person.login()[0] == 0
    protected.save_own_key(person, repository, own_model)
    token = person.saved()["access_token"]
    person.run("models", cwd=repository)
    calls = Calls(token, project, (shared_model, own_model))
    calls.admin = admin
    return calls


def link_view(admin):
    for _ in range(30):
        status, report, _ = admin.fetch("/api/gateway-link?fresh=1")
        if status == 200 and report.get("state") != "reading":
            return report
        time.sleep(2)
    return {"state": "unread", "status": status}


def shown(report):
    return {
        "state": report.get("state"), "encrypted": report.get("encrypted"),
        "off_reason": report.get("off_reason"), "problems": report.get("problems"),
        "copies": [row["calls"] for row in report.get("copies", [])],
    }


def run_cases():
    env = os.environ
    chart, image = env["KEEPLANE_UPGRADE_CHART"], env["KEEPLANE_UPGRADE_APP_IMAGE"]
    released = env["KEEPLANE_RELEASED_CHART"], env["KEEPLANE_RELEASED_APP_IMAGE"]
    main = env["KEEPLANE_MAIN_CHART"], env["KEEPLANE_MAIN_APP_IMAGE"]
    cases = []

    def record(identifier, passed, observed):
        cases.append({"id": identifier, "verdict": "pass" if passed else "fail",
                      "observed": observed})
        print(identifier, cases[-1]["verdict"], json.dumps(observed), flush=True)

    install_released(*released)
    make_secret()
    with tempfile.TemporaryDirectory(prefix="keeplane-ktls-") as folder:
        calls = developer(folder)
        calls.thread.start()
        try:
            scenario(calls, chart, image, released, main, record)
        finally:
            calls.stop.set()
            calls.thread.join(timeout=90)
    report = {
        "suite": "The TLS link on Kubernetes",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed")
    return report


def scenario(calls, chart, image, released, main, record):
    admin = calls.admin
    record("KTLS-01", calls.settle(), {"released": calls.since(0)})

    before = revision()
    refused = try_helm_upgrade(chart, image, True)
    record(
        "KTLS-02",
        refused.returncode != 0
        and "does not serve the TLS port on every pod yet" in refused.stderr
        and revision() == before,
        {"exit": refused.returncode, "revision_unchanged": revision() == before},
    )

    settled, seen = step(calls, lambda: helm_upgrade(chart, image, False))
    view = shown(link_view(admin))
    plain = {copy: callbacks(copy) for copy in COPIES}
    record(
        "KTLS-03",
        settled
        and all(rows == {("keeplane-app:3000", False)} for rows in plain.values())
        and view["copies"] == ["plain", "plain"]
        and view["off_reason"] == "gateway_not_moved",
        {"calls": seen, "view": view},
    )

    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True))
    moved = {copy: callbacks(copy) for copy in COPIES}
    used = connections()
    view = shown(link_view(admin))
    record(
        "KTLS-04",
        settled
        and all(rows == {(HOST + ":3443", True)} for rows in moved.values())
        and all(row["3443"] > 0 and row["3000"] == 0 for row in used.values())
        and view["state"] in ("ok", "warning")
        and view["copies"] == ["tls", "tls"]
        and len(app_pods()) == 2,
        {"calls": seen, "connections": used, "view": view},
    )

    before = restarts()
    names = [pod["metadata"]["name"] for pod in app_pods()]
    old = in_pod(names[0], "app", SERVED)

    def renew():
        make_secret()
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if all(in_pod(name, "app", SERVED) != old for name in names):
                return
            time.sleep(5)

    settled, seen = step(calls, renew)
    new = {in_pod(name, "app", SERVED) for name in names}
    record(
        "KTLS-05",
        settled and old not in new and len(new) == 1 and restarts() == before
        and seen["refused"] == 0
        and [pod["metadata"]["name"] for pod in app_pods()] == names,
        {"calls": seen, "served_changed": old not in new,
         "gateway_restarts_unchanged": restarts() == before},
    )

    frozen = names[0]
    probe = {}

    def freeze():
        assert int(in_pod(frozen, "app", SIGNAL, "SIGSTOP")) >= 2
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                pod = next(p for p in app_pods() if p["metadata"]["name"] == frozen)
                if not ready(pod):
                    break
                time.sleep(2)
            time.sleep(5)
            address = pod["status"]["podIP"]
            listed = {}
            for service in ("keeplane-app", SERVICE):
                slices = json.loads(kubectl(
                    "get", "endpointslices", "-o", "json",
                    "-l", "kubernetes.io/service-name=" + service))["items"]
                listed[service] = any(
                    address in entry["addresses"]
                    and entry["conditions"].get("ready")
                    for row in slices for entry in row["endpoints"] or [])
            probe.update(ready=ready(pod), still_serving=listed)
            mark = len(calls.rows)
            time.sleep(20)
            probe["while_frozen"] = calls.since(mark)
        finally:
            in_pod(frozen, "app", SIGNAL, "SIGCONT")

    settled, seen = step(calls, freeze)
    probe["app_restarts"] = sum(
        row["restartCount"]
        for pod in app_pods()
        for row in pod["status"]["containerStatuses"]
    )
    record(
        "KTLS-06",
        # Connections the gateway already holds can still reach the pod, so
        # what calls saw is recorded and not judged.
        settled and probe["ready"] is False and not any(probe["still_serving"].values()),
        {**probe, "whole": seen},
    )

    # A pod of the release namespace that is no part of the release.
    kubectl("run", "ktls-stranger", "--image=" + image, "--restart=Never",
            "--command", "--", "sleep", "3600")
    kubectl("wait", "--for=condition=Ready", "pod/ktls-stranger", "--timeout=120s")
    target = app_pods()[0]["status"]["podIP"]
    control = in_pod("ktls-stranger", "ktls-stranger", REACH, target, "3443")
    settled, seen = step(calls, lambda: helm_upgrade(
        chart, image, True, {"networkPolicy": POLICIES}))
    target = app_pods()[0]["status"]["podIP"]
    controller = json.loads(protected.kubectl(
        "-n", "ingress-nginx", "get", "service", "ingress-nginx-controller",
        "-o", "json").stdout)["spec"]["clusterIP"]
    reached = {
        "stranger_before_policies": control,
        "stranger_to_3443": in_pod(
            "ktls-stranger", "ktls-stranger", REACH, target, "3443"),
        "gateway_to_3443": in_pod(COPIES[0], "model-enroller", REACH, target, "3443"),
        "gateway_to_elsewhere": in_pod(
            COPIES[0], "model-enroller", REACH, controller, "443"),
    }
    kubectl("delete", "pod", "ktls-stranger", "--wait=false")
    record(
        "KTLS-07",
        settled and reached == {
            "stranger_before_policies": "reached", "stranger_to_3443": "blocked",
            "gateway_to_3443": "reached", "gateway_to_elsewhere": "blocked",
        },
        {**reached, "calls": seen},
    )

    observed = {}
    settled_all = True
    for label, action in (
        ("calls_back_to_3000", lambda: helm_upgrade(chart, image, False)),
        ("link_removed", lambda: helm_upgrade(chart, image)),
        ("back_to_main", lambda: helm_upgrade(*main)),
    ):
        settled, observed[label] = step(calls, action)
        settled_all &= settled
    remaining = [name for name in kubectl("get", "networkpolicies", "-o", "name").split()
                 if "store-check" in name]
    record("KTLS-08", settled_all and not remaining,
           {**observed, "store_check_rules": remaining})

    before_link = revision()
    observed, settled_all = {}, True
    for label, action in (
        ("main_to_this", lambda: helm_upgrade(chart, image, False)),
        ("calls_to_tls", lambda: helm_upgrade(chart, image, True)),
    ):
        settled, observed[label] = step(calls, action)
        settled_all &= settled
    record(
        "KTLS-09",
        settled_all and all(
            callbacks(copy) == {(HOST + ":3443", True)} for copy in COPIES),
        observed,
    )

    # One rollback over both steps, as the guide says not to.
    views = []
    watching = threading.Event()

    def watch():
        while not watching.is_set():
            with contextlib.suppress(Exception):
                row = shown(link_view(admin))
                if not views or views[-1] != row:
                    views.append(row)
            watching.wait(3)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        settled, seen = step(calls, lambda: (
            upgrade.helm("rollback", upgrade.RELEASE, str(before_link), "--wait",
                         "--timeout", "480s", timeout=540), rollouts()))
    finally:
        watching.set()
        watcher.join(timeout=90)
    record(
        "KTLS-10",
        settled,
        {"recovered_by_itself": settled, "calls": seen, "views": views},
    )

    # As a tool that renders without the cluster: the gateway is moved while no
    # app pod serves the port.
    rendered = subprocess.run(
        [upgrade.HELM, "template", upgrade.RELEASE, chart, "--namespace",
         upgrade.NAMESPACE, *helm_arguments(chart, image, True)[3:]],
        capture_output=True, text=True, timeout=120, cwd=ROOT, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr[-300:]
    documents = rendered.stdout.split("\n---\n")

    def apply(*wanted):
        chosen = [
            document for document in documents
            if any(f"\nkind: {kind}\n" in "\n" + document + "\n"
                   and f"\n  name: {name}\n" in document + "\n"
                   for kind, name in wanted)
        ]
        assert len(chosen) == len(wanted), "the render lacks a document"
        kubectl("apply", "-f", "-", data="\n---\n".join(chosen))

    mark = len(calls.rows)
    apply(("ConfigMap", "keeplane-app-tls-ca"), ("Service", SERVICE),
          ("StatefulSet", "keeplane-gateway"))
    kubectl("rollout", "status", "statefulset/keeplane-gateway", "--timeout=420s",
            timeout=440)
    time.sleep(30)
    early = calls.since(mark)
    tail = len(calls.rows) - 20
    refused_now = not any(row[1] for row in calls.rows[tail:])
    used = connections()
    hosts = {copy: callbacks(copy) for copy in COPIES}
    settled, seen = step(calls, lambda: (
        apply(("Deployment", "keeplane-app")), rollouts()))
    record(
        "KTLS-11",
        refused_now and settled
        and all(rows == {(HOST + ":3443", True)} for rows in hosts.values())
        and all(row["3000"] == 0 for row in used.values()),
        {"while_no_pod_serves": early, "connections": used,
         "after_the_listener": seen},
    )


def test_kind_app_link():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0
