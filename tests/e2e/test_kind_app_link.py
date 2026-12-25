"""The TLS link from the managed gateway to the app on kind: KTLS-01 to KTLS-16.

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
import hashlib
import json
import os
import secrets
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
# In the order they run: closing the plain port (12 to 15) starts from KTLS-09,
# and replacing the certificate authority (16) follows it.
CASES = tuple(
    f"KTLS-{number:02d}" for number in (*range(1, 10), 13, 12, 15, 14, 16, 10, 11)
)
COPIES = protected.COPIES
SECRET = "keeplane-app-tls"
SERVICE = "keeplane-app-tls"
HOST = f"{SERVICE}.keeplane-protected.svc"
# Helm keeps ten revisions; the cases go back further than that.
HISTORY = ("--history-max", "40")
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


# The status of a POST to each runtime check on the plain port.
PLAIN = """
import json, urllib.error, urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
found = []
for path in ('installed/entry', 'installed/selected',
             'installed/operator-validation', 'installed-provider-token'):
    url = 'http://keeplane-app:3000/internal/runtime/' + path
    try:
        found.append(opener.open(url, b'{}', timeout=10).status)
    except urllib.error.HTTPError as refused:
        found.append(refused.code)
    except OSError:
        found.append('blocked')
print(json.dumps(found))
"""
FILE_DIGEST = """
import hashlib, sys
print(hashlib.sha256(open(sys.argv[1], 'rb').read().strip()).hexdigest())
"""


# The guide's commands for one pod, as they are written there.
CA_COUNT = (
    "print(open('/run/keeplane-app-tls-ca/ca.crt').read().count('BEGIN CERT'))"
)
SERVED_NOW = (
    "import hashlib, ssl; print(hashlib.sha256(ssl.PEM_cert_to_DER_cert("
    "ssl.get_server_certificate(('127.0.0.1', 3443)))).hexdigest())"
)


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


def helm_arguments(chart, image, link=None, extra=None, close=None, ca=None):
    values = Path(tempfile.mkstemp(suffix=".json")[1])
    content = {"app": {"image": image, "pullPolicy": "IfNotPresent"}}
    if link is not None:
        content["gatewayLink"] = {
            "certificateSecret": SECRET, "ca": ca or CA.read_text(),
            "gatewayCalls": link,
        }
        if close is not None:
            content["gatewayLink"]["closePlainPort"] = close
    content.update(extra or {})
    values.write_text(json.dumps(content))
    return ["upgrade", upgrade.RELEASE, chart,
            "-f", "deploy/local/protected-values.yaml", "-f", str(values)]


def helm_upgrade(chart, image, link=None, extra=None, close=None, ca=None):
    upgrade.helm(
        *helm_arguments(chart, image, link, extra, close, ca), "--wait",
        "--timeout", "480s", *HISTORY,
        timeout=540,
    )
    rollouts()


def try_helm_upgrade(chart, image, link, close=None, dry=False, ca=None):
    command = [upgrade.HELM, "--kubeconfig", upgrade.KUBECONFIG, "--namespace",
               upgrade.NAMESPACE,
               *helm_arguments(chart, image, link, close=close, ca=ca),
               # An upgrade that fails in a hook makes a revision, and prunes.
               *HISTORY, "--timeout", "240s",
               *(["--dry-run=server"] if dry else [])]
    # As long as a refusal by the pre-upgrade check can take.
    return subprocess.run(command, capture_output=True, text=True, timeout=300,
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


def refusal(result, phrase):
    return result.returncode != 0 and phrase in result.stderr


def check_command():
    """The guide's check before closing, as it is written there."""
    result = protected.kubectl(
        "-n", upgrade.NAMESPACE, "exec", "deploy/keeplane-app", "-c", "app", "--",
        "python", "manage.py", "check_plain_port_closing")
    said = "still calls Keeplane over plain HTTP" in result.stderr
    return {"exit": result.returncode, "says_plain": said}


def plain_answers(pod, container):
    return json.loads(in_pod(pod, container, PLAIN))


@contextlib.contextmanager
def copy_not_ready(copy):
    """One gateway copy replaced by a pod that cannot be scheduled."""
    node = protected.kubectl("get", "nodes", "-o", "name").stdout.split()[0]
    assert protected.kubectl("cordon", node).returncode == 0
    try:
        kubectl("delete", "pod", copy, timeout=300)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            status = json.loads(kubectl(
                "get", "statefulset", "keeplane-gateway", "-o", "json"))["status"]
            if (status.get("replicas"), status.get("readyReplicas")) == (2, 1):
                break
            time.sleep(2)
        yield status.get("readyReplicas")
    finally:
        assert protected.kubectl("uncordon", node).returncode == 0
        rollouts()


def replace_callback_key(wait_for_the_app):
    """The installation reference's manual step, then the copies' restart."""
    key = secrets.token_urlsafe(32)
    # Kept in the run's private folder, so that the result scan knows it.
    kept = RUNTIME / "kind-protected/rotated-callback-key"
    kept.touch(mode=0o600)
    kept.write_text(key)
    descriptor, patch_file = tempfile.mkstemp()
    with os.fdopen(descriptor, "w") as stream:
        json.dump({"stringData": {"callback-key": key}}, stream)
    try:
        kubectl("patch", "secret", "keeplane-gateway-keys", "--type", "merge",
                "--patch-file", patch_file)
    finally:
        os.unlink(patch_file)
    digest = hashlib.sha256(key.encode()).hexdigest()
    if wait_for_the_app:
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline and any(
            in_pod(pod["metadata"]["name"], "app", FILE_DIGEST,
                   "/run/gateway-keys/callback-key") != digest for pod in app_pods()
        ):
            time.sleep(5)
    kubectl("rollout", "restart", "statefulset/keeplane-gateway")
    rollouts()
    return digest


def closing(calls, chart, image, record):
    """From both upgrades done: refuse, close, replace the key, open, roll back."""
    admin = calls.admin
    observed, ok = {}, True

    def note(label, passed, value):
        nonlocal ok
        observed[label] = value
        ok &= bool(passed)

    def port():
        return link_view(admin).get("plain_port")

    def refused_closing(**options):
        before = revision()
        result = try_helm_upgrade(chart, image, True, close=True, **options)
        return (refusal(result, "every gateway copy has been replaced")
                and revision() == before)

    settled, seen = step(calls, lambda: helm_upgrade(chart, image, False))
    link_only = revision()
    note("to_link_only", settled, seen)
    before_move = check_command()
    note("check_while_plain", before_move["exit"] != 0 and before_move["says_plain"],
         before_move)
    note("closing_with_the_move_refused", refused_closing(), True)
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True))
    note("calls_to_tls", settled, seen)
    after_move = check_command()
    note("check_after_the_move", after_move["exit"] == 0, after_move)
    with copy_not_ready(COPIES[1]) as ready_copies:
        first = refused_closing()
    note("first_closing_with_a_copy_not_ready_refused",
         ready_copies == 1 and first and calls.settle(), ready_copies)
    record("KTLS-13", ok, observed)

    observed, ok = {}, True
    rules = {"networkPolicy": POLICIES}
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True, rules))
    note("rules_on", settled, seen)

    def reach(port_number):
        target = app_pods()[0]["status"]["podIP"]
        return in_pod(COPIES[0], "model-enroller", REACH, target, str(port_number))

    note("gateway_to_3000_before", reach(3000) == "reached", reach(3000))
    settled, seen = step(calls, lambda: helm_upgrade(
        chart, image, True, rules, close=True))
    note("closing", settled, seen)
    note("gateway_to_3000", reach(3000) == "blocked", reach(3000))
    note("gateway_to_3443", reach(3443) == "reached", reach(3443))
    settled, seen = step(calls, lambda: (
        kubectl("delete", "pod", COPIES[0], timeout=300), rollouts()))
    note("a_copy_restarted", settled and callbacks(COPIES[0]) == {
        (HOST + ":3443", True)}, seen)
    used = connections()
    note("connections", all(
        row["3000"] == 0 and row["3443"] > 0 for row in used.values()), used)
    view = link_view(admin)
    note("view", view.get("plain_port") == "closed" and view.get("encrypted"),
         {**shown(view), "plain_port": view.get("plain_port")})
    # With the rules on a gateway pod cannot connect, so the answers are read off.
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True, close=True))
    note("rules_off", settled, seen)
    for label, pod, container in (
        ("from_a_gateway_pod", COPIES[0], "model-enroller"),
        ("from_an_app_pod", app_pods()[0]["metadata"]["name"], "app"),
    ):
        answers = plain_answers(pod, container)
        note(label, answers == [404] * 4, answers)
    record("KTLS-12", ok, observed)

    settled, seen = step(calls, lambda: replace_callback_key(False))
    digests = {
        in_pod(pod["metadata"]["name"], "app", FILE_DIGEST,
               "/run/gateway-keys/callback-key") for pod in app_pods()
    } | {
        in_pod(copy, "model-enroller", FILE_DIGEST, "/installed/callback-key")
        for copy in COPIES
    }
    record("KTLS-15", settled and len(digests) == 1,
           {"restart_at_once": seen, "one_key_everywhere": len(digests) == 1})

    observed, ok = {}, True
    before = revision()
    result = try_helm_upgrade(chart, image, True)
    note("missing_value_refused",
         refusal(result, "closePlainPort is not set") and revision() == before
         and port() == "closed", result.returncode)
    with copy_not_ready(COPIES[1]) as ready_copies:
        result = try_helm_upgrade(chart, image, True, close=True, dry=True)
    note("closed_release_with_a_copy_not_ready_not_refused",
         ready_copies == 1 and result.returncode == 0 and calls.settle(),
         result.returncode)
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True, close=False))
    note("set_to_false", settled and port() == "open", seen)
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True, close=True))
    note("closed_again", settled and port() == "closed", seen)
    # One rollback over the closing and gatewayCalls, which runs no check.
    settled, seen = step(calls, lambda: (
        upgrade.helm("rollback", upgrade.RELEASE, str(link_only), "--wait",
                     "--timeout", "480s", *HISTORY, timeout=540), rollouts()))
    note("rollback_over_both", settled and port() == "open", seen)
    settled, seen = step(calls, lambda: helm_upgrade(chart, image, True))
    note("calls_to_tls_again", settled, seen)
    record("KTLS-14", ok, observed)


def new_authority(folder):
    """A new CA and a certificate under it, by the guide's commands."""
    folder.mkdir(mode=0o700, exist_ok=True)

    def openssl(*arguments):
        result = subprocess.run(["openssl", *arguments], cwd=folder, capture_output=True,
                                text=True, timeout=60, check=False)
        assert result.returncode == 0, f"openssl {arguments[0]} failed"

    mask = os.umask(0o077)
    try:
        openssl("req", "-x509", "-newkey", "rsa:3072", "-sha256", "-days", "1825",
                "-subj", "/CN=Keeplane app link CA 2",
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-keyout", "ca.key", "-out", "ca.crt", "-nodes")
        (folder / "leaf.cnf").write_text(
            f"subjectAltName=DNS:{HOST}\nbasicConstraints=critical,CA:FALSE\n"
            "extendedKeyUsage=serverAuth\n")
        openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + HOST,
                "-keyout", "tls.key", "-out", "tls.csr")
        openssl("x509", "-req", "-in", "tls.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                "-CAcreateserial", "-days", "397", "-extfile", "leaf.cnf",
                "-out", "tls.crt")
    finally:
        os.umask(mask)


def fingerprint(certificate):
    """What the guide's ``openssl x509 ... | sha256sum`` prints."""
    der = subprocess.run(["openssl", "x509", "-in", str(certificate), "-outform", "DER"],
                         capture_output=True, timeout=60, check=True).stdout
    return hashlib.sha256(der).hexdigest()


def replace_secret(folder):
    """The guide's command for a Secret of type kubernetes.io/tls."""
    rendered = kubectl(
        "create", "secret", "tls", SECRET, f"--cert={folder / 'tls.crt'}",
        f"--key={folder / 'tls.key'}", "--dry-run=client", "-o", "yaml")
    kubectl("apply", "-f", "-", data=rendered)


def link_pods():
    """Every pod that reads the CA, with the container the guide names."""
    found = [(copy, "model-enroller") for copy in COPIES]
    return found + [(pod["metadata"]["name"], "app") for pod in app_pods()]


def wait_for(found, timeout=300):
    deadline = time.monotonic() + timeout
    while not found():
        assert time.monotonic() < deadline, "the pods did not take the change"
        time.sleep(5)


def authorities(count):
    return lambda: all(
        in_pod(pod, container, CA_COUNT) == str(count) for pod, container in link_pods()
    )


def serving(expected):
    return lambda: all(
        in_pod(pod["metadata"]["name"], "app", SERVED_NOW) == expected
        for pod in app_pods()
    )


def copy_identities():
    return {
        pod["metadata"]["name"]: pod["metadata"]["uid"]
        for pod in pods("app.kubernetes.io/name=agentgateway-standalone")
    }


def replace_authority(calls, chart, image, record):
    """The guide's four steps with calls running, then the old CA's certificate."""
    global CA  # the cases after this one go on with the new authority
    folder = RUNTIME / "kind-protected/app-link-replaced"
    new_authority(folder)
    old, new = CA.read_text(), (folder / "ca.crt").read_text()
    wanted = fingerprint(folder / "tls.crt")
    observed, ok = {}, True

    def note(label, passed, value):
        nonlocal ok
        observed[label] = value
        ok &= bool(passed)

    def upgraded(label, ca, then=None):
        # A returned upgrade is a passed store check, before and after the roll.
        def act():
            helm_upgrade(chart, image, True, ca=ca)
            if then:
                wait_for(then)

        settled, seen = step(calls, act)
        note(label, settled and seen["longest_refused_seconds"] < 10, seen)

    copies, restarted = copy_identities(), restarts()
    upgraded("1_both_authorities", old + new, authorities(2))

    app_pod = app_pods()[0]["metadata"]["name"]
    settled, seen = step(calls, lambda: (
        kubectl("delete", "pod", COPIES[0], app_pod, timeout=300), rollouts()))
    now = copy_identities()
    note("a_copy_and_an_app_pod_restarted",
         settled and authorities(2)() and now[COPIES[1]] == copies[COPIES[1]]
         and now[COPIES[0]] != copies[COPIES[0]], seen)
    copies = now

    settled, seen = step(calls, lambda: (
        replace_secret(folder), wait_for(serving(wanted))))
    note("3_new_certificate", settled and seen["longest_refused_seconds"] < 10, seen)
    upgraded("3_the_check_passes", old + new)
    upgraded("4_new_authority_only", new, authorities(1))
    note("no_copy_restarted_by_itself",
         copy_identities() == copies and restarts() == restarted, True)

    # A certificate under the old CA: what make_secret issues.
    mark = len(calls.rows)
    make_secret()
    wait_for(lambda: all(
        in_pod(pod["metadata"]["name"], "app", SERVED_NOW) != wanted
        for pod in app_pods()))
    time.sleep(20)
    last = len(calls.rows)
    wait_for(lambda: len(calls.rows) >= last + 6, timeout=180)
    refused_now = not any(row[1] for row in calls.rows[last:])
    note("old_authority_refused_by_the_gateway", refused_now, calls.since(mark))
    result = try_helm_upgrade(chart, image, True, ca=new)
    said = kubectl("logs", "-l", "job-name=keeplane-gateway-store-check", "--tail=20")
    note("old_authority_refused_by_the_check",
         refusal(result, "pre-upgrade hooks failed")
         and "does not pass against gatewayLink.ca" in said, result.returncode)
    settled, seen = step(calls, lambda: (
        replace_secret(folder), wait_for(serving(wanted))))
    note("the_new_certificate_again", settled, seen)
    CA = folder / "ca.crt"
    record("KTLS-16", ok, observed)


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

    closing(calls, chart, image, record)
    replace_authority(calls, chart, image, record)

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
                         "--timeout", "480s", *HISTORY, timeout=540), rollouts()))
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
