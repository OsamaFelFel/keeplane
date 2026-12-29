"""The chart's log and request database settings on kind: GLK-01 and GLK-02.

A managed install without the model enroller, on PostgreSQL, with two gateway
copies: the local trial's values file (``deploy/local/values.yaml``), which
sets none of the three settings, in a namespace of its own that this test
makes, with its own keys and fixtures, and removes. GLK-01 installs the chart;
GLK-02 installs the released chart and upgrades it with the same values file.
The plain-English cases are in kubernetes-log-settings-cases.md.

``KEEPLANE_UPGRADE_CHART`` and ``KEEPLANE_UPGRADE_APP_IMAGE`` name the chart
and app image under test (default: the repository's chart and the image
``kind-up.sh`` loads). ``KEEPLANE_RELEASED_CHART`` and
``KEEPLANE_RELEASED_APP_IMAGE`` name the released ones GLK-02 starts from. The
test refuses any Kubernetes context but kind-keeplane, needs the cluster's
port 30080 free and never prints a key or a marked text.
"""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest
from integrations.gateway.agentgateway import admin_limit

from tests.support import log_text
from tests.support.client import Browser
from tests.support.kind_trial import CONTEXT, kind_kubeconfig

ROOT = Path(__file__).resolve().parents[2]
KUBECONFIG = kind_kubeconfig()
HELM = os.environ.get("KEEPLANE_HELM_BIN", "helm")
CHART = os.environ.get("KEEPLANE_UPGRADE_CHART", "deploy/helm/keeplane")
APP_IMAGE = os.environ.get("KEEPLANE_UPGRADE_APP_IMAGE", "keeplane-preview:kind-local")
NAMESPACE = "keeplane-logs"
RELEASE = "keeplane"
VALUES = "deploy/local/values.yaml"
BASE = "http://127.0.0.1:13000"
COPIES = (RELEASE + "-gateway-0", RELEASE + "-gateway-1")
URLS = [
    f"http://{copy}.{RELEASE}-gateway-copies.{NAMESPACE}.svc:4000" for copy in COPIES
]
UPSTREAM = "gpt-5-mini"
WANTED = {"accessLog": admin_limit.PINS["accessLog"], "logging": admin_limit.LOGGING}

# Each copy's own loaded configuration, read with the admin key in the app pod.
LOADED = """
import json, os, pathlib, sys, urllib.request
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
found = []
for url in json.load(sys.stdin):
    request = urllib.request.Request(url + '/api/config',
        headers={'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(request, timeout=10) as response:
        config = json.load(response)
    found.append({
        'accessLog': (config.get('frontendPolicies') or {}).get('accessLog'),
        'logging': (config.get('config') or {}).get('logging'),
    })
print(json.dumps(found))
"""

# One request to each copy with a mark in its query, which the access log keeps.
QUERY = """
import json, os, pathlib, sys, urllib.request
urls, mark = json.load(sys.stdin)
key = pathlib.Path(os.environ['GATEWAY_RUNTIME_KEY_FILE']).read_text().strip()
for url in urls:
    request = urllib.request.Request(url + '/v1/models?mark=' + mark,
        headers={'Authorization': 'Bearer ' + key})
    urllib.request.urlopen(request, timeout=10).close()
print(json.dumps(True))
"""


def run(*command, data=None, timeout=600):
    result = subprocess.run(
        command, input=data, capture_output=True, text=True, timeout=timeout,
        cwd=ROOT, check=False,
    )  # fmt: skip
    assert result.returncode == 0, (
        f"{command[0]} failed: {result.stderr.strip()[-300:]}"
    )
    return result.stdout


def kubectl(*args, data=None):
    return run(
        "kubectl", "--kubeconfig", KUBECONFIG, "-n", NAMESPACE, *args, data=data
    )


def in_app(script, data):
    out = kubectl(
        "exec", "-i", "deploy/keeplane-app", "-c", "app", "--", "python", "-c",
        script, data=json.dumps(data),
    )  # fmt: skip
    return json.loads(out.splitlines()[-1])


def private(path, text):
    path.touch(mode=0o600)
    path.write_text(text)
    return path


def remove_namespace():
    kubectl("delete", "namespace", NAMESPACE, "--ignore-not-found", "--timeout=300s")


def fixtures(folder):
    """A fresh namespace with the keys, fixtures and database the values need;
    returns the first admin's password and the fixture provider's key."""
    sys.path.insert(0, str(ROOT / "deploy/local"))
    from up import preview_tls

    remove_namespace()
    kubectl("create", "namespace", NAMESPACE)
    keys = {}
    for kind in ("runtime", "admin"):
        value = secrets.token_urlsafe(32)
        digest = "sha256:" + hashlib.sha256(value.encode()).hexdigest()
        keys[f"{kind}-key"] = private(folder / f"{kind}-key", value + "\n")
        keys[f"{kind}-key-hash"] = private(folder / f"{kind}-key-hash", digest + "\n")
    password, cloud_key = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    tls = folder / "tls"
    preview_tls(tls)
    for name, files in (
        ("keeplane-gateway-keys", keys),
        ("keeplane-gateway-db", {
            "password": private(folder / "db", secrets.token_urlsafe(32))}),
        ("keeplane-first-admin", {
            "first-admin-password": private(folder / "admin", password + "\n")}),
        ("cloud-provider-key", {"key": private(folder / "cloud", cloud_key + "\n")}),
        ("cloud-provider-tls", {
            name: tls / name for name in ("provider.pem", "provider.key", "ca.pem")}),
    ):  # fmt: skip
        kubectl("create", "secret", "generic", name,
                *[f"--from-file={key}={path}" for key, path in files.items()])  # fmt: skip
    for name, source in (
        ("cloud-provider-ca", f"ca.crt={tls / 'ca.pem'}"),
        ("model-fixture", "mock_model.py=tests/fixtures/mock_model.py"),
        ("cloud-provider-fixture", "cloud_provider.py=tests/fixtures/cloud_provider.py"),
    ):
        kubectl("create", "configmap", name, "--from-file=" + source)
    for name in ("model", "cloud-provider", "postgres"):
        kubectl("apply", "-f", f"deploy/local/{name}-fixture.yaml")
    for name in ("model", "cloud-provider", "postgres"):
        kubectl("rollout", "status", "deployment/" + name, "--timeout=300s")
    return password, cloud_key


def deploy(chart, image):
    """Install or upgrade the release with the values file and wait for it."""
    run(
        HELM, "--kubeconfig", KUBECONFIG, "--namespace", NAMESPACE, "upgrade",
        "--install", RELEASE, chart, "-f", VALUES, "--set", "app.image=" + image,
        "--set", "app.pullPolicy=IfNotPresent", "--wait", "--timeout", "480s",
    )  # fmt: skip
    kubectl("rollout", "status", "deployment/keeplane-app", "--timeout=300s")
    kubectl("rollout", "status", "statefulset/keeplane-gateway", "--timeout=300s")


def signed_in(password):
    admin = Browser(BASE)
    deadline = time.monotonic() + 180
    while True:
        try:
            if admin.login("first-admin", password)[0] == 200:
                return admin
        except (OSError, ValueError, RuntimeError):
            pass
        assert time.monotonic() < deadline, "The first admin could not sign in"
        time.sleep(3)


def add_model(admin, payload):
    status, result, _ = admin.fetch("/api/models", payload, method="POST")
    assert status == 200, (status, result)


def ask(admin, model):
    status, _, _ = admin.fetch(
        "/api/ask", {"model": model, "prompt": "fixture"}, method="POST"
    )
    return status


def copy_uids():
    pods = json.loads(kubectl("get", "pods", "-o", "json"))["items"]
    return {
        pod["metadata"]["uid"] for pod in pods if pod["metadata"]["name"] in COPIES
    }


def database(statement):
    return kubectl(
        "exec", "deploy/postgres", "--", "psql", "-U", "keeplane", "-d", "keeplane",
        "-Atc", statement,
    ).strip()  # fmt: skip


def pod_logs():
    """(every pod's log, each gateway copy's own log)."""
    everything, gateway = [], []
    for pod in kubectl("get", "pods", "-o", "name").split():
        everything.append(kubectl("logs", pod, "--all-containers"))
        if pod.split("/")[-1] in COPIES:
            gateway.append(kubectl("logs", pod, "-c", "agentgateway"))
    return "\n".join(everything), gateway


def marked_requests(admin, cloud_key):
    """KDEV-05's marked requests, and its search of every pod's log and the
    gateway's database, after a mark in a query shows the search finds what is
    there."""
    model = "glk-" + uuid.uuid4().hex[:8]
    add_model(admin, {
        "name": model, "model": UPSTREAM, "source": "openai", "key_choice": "shared",
        "shared_key": cloud_key, "approved_classes": ["Public"],
    })  # fmt: skip
    since = database("SELECT now()")
    answered = ask(admin, model)
    query = log_text.mark()
    in_app(QUERY, [URLS, query])
    marks, expected = {}, {}
    for label, text, body, wanted in log_text.sends(model):
        marks[label], expected[label] = text, (body, wanted)
    sent = {
        label: in_app(log_text.FROM_APP, [URLS, [body]])
        for label, (body, _) in expected.items()
    }
    marks["ask-refusal"], prompt = log_text.refused_prompt()
    ask_status, _, _ = admin.fetch(
        "/api/ask", {"model": model, "prompt": prompt}, method="POST"
    )
    time.sleep(5)
    everything, gateway = pod_logs()
    in_logs = log_text.found(marks, everything)
    control = [query in log for log in gateway]
    missing = log_text.missing_lines("\n".join(gateway), model)
    dump = kubectl(
        "exec", "deploy/postgres", "--", "pg_dump", "-U", "keeplane", "-d", "keeplane"
    )
    in_database = log_text.found(marks, dump)
    rows = 0
    if database("SELECT to_regclass('request_logs')"):
        rows = int(database(
            f"SELECT count(*) FROM request_logs WHERE started_at > '{since}'"
        ))  # fmt: skip
    passed = (
        answered == 200
        and all(
            len(sent[label]) == len(COPIES)
            and all(status in wanted for status in sent[label])
            for label, (_, wanted) in expected.items()
        )
        and ask_status == 400
        and control == [True] * len(COPIES)
        and not in_logs
        and not missing
        # The stored models are in the dump, so an empty or other one would show.
        and model in dump
        and not in_database
        and not rows
    )
    return passed, {
        "answered": answered,
        "sent": sent,
        "ask": ask_status,
        "mark_in_query_found": control,
        "marks_in_logs": in_logs,
        "lines_missing": missing,
        "database_read": model in dump,
        "marks_in_database": in_database,
        "request_rows": rows,
    }


def checked(admin, cloud_key):
    """Every copy runs the three settings, and the marked requests leave
    nothing behind."""
    loaded = in_app(LOADED, URLS)
    clean, observed = marked_requests(admin, cloud_key)
    return loaded == [WANTED] * len(COPIES) and clean, {"loaded": loaded, **observed}


def fresh_install(folder):
    password, cloud_key = fixtures(folder)
    deploy(CHART, APP_IMAGE)
    return checked(signed_in(password), cloud_key)


def upgrade(folder):
    chart = os.environ.get("KEEPLANE_RELEASED_CHART")
    image = os.environ.get("KEEPLANE_RELEASED_APP_IMAGE")
    assert chart and image, "Name the released chart and app image"
    password, cloud_key = fixtures(folder)
    deploy(chart, image)
    admin = signed_in(password)
    add_model(admin, {"name": "glk-local", "source": "fixture", "model": "mock-local"})
    before, old = ask(admin, "glk-local"), copy_uids()
    deploy(CHART, APP_IMAGE)
    admin = signed_in(password)
    new = copy_uids()
    after = ask(admin, "glk-local")
    passed, observed = checked(admin, cloud_key)
    every_copy_new = len(old) == len(new) == len(COPIES) and not old & new
    return passed and every_copy_new and before == after == 200, {
        "asked_before": before,
        "asked_after": after,
        "every_copy_new": every_copy_new,
        **observed,
    }


def run_cases():
    context = run("kubectl", "--kubeconfig", KUBECONFIG, "config", "current-context")
    assert context.strip() == CONTEXT, "Not the kind-keeplane context"
    cases = []
    try:
        for case, steps in (("GLK-01", fresh_install), ("GLK-02", upgrade)):
            with tempfile.TemporaryDirectory(prefix="keeplane-glk-") as folder:
                passed, observed = steps(Path(folder))
            cases.append({
                "id": case, "verdict": "pass" if passed else "fail",
                "observed": observed,
            })  # fmt: skip
            print(f"{case}: {cases[-1]['verdict']} {json.dumps(observed)}",
                  file=sys.stderr)  # fmt: skip
    finally:
        remove_namespace()
    return {"cases": cases}


def test_kind_log_settings(report_file, capsys):
    from tests.support.cases import verify_cases

    report_file.write_text(json.dumps(run_cases(), indent=2) + "\n")
    verify_cases(__file__, capsys.readouterr().out, report_file)


pytestmark = [pytest.mark.kubernetes]
