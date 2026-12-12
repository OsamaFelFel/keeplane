"""Helm upgrade and rollback on the protected release in kind: UPG-01 to UPG-03.

Runs against the protected developer release that ``deploy/local/kind_protected.py``
installs on the kind cluster (release ``keeplane``, namespace
``keeplane-protected``). It upgrades that release with a changed value, checks
the new revision serves and carries the change, rolls back to the first
revision and checks the revision serves again with the change gone. The
plain-English cases are in kubernetes-upgrade-cases.md.

Two environment variables let a release run test the chart it is about to
publish: ``KEEPLANE_UPGRADE_CHART`` is the chart folder or package to upgrade to
(default: the repository's chart), and ``KEEPLANE_UPGRADE_APP_IMAGE`` the app
image by digest to run after the upgrade (default: the running one). The test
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
        helm(
            "upgrade", RELEASE, chart, "-f", str(path),
            "--set", "app.resources.requests.cpu=" + CHANGED_CPU,
            "--wait", "--timeout", "480s", timeout=540,
        )  # fmt: skip
    rolled_out()
    upgraded = history()[-1]
    container = app_container()
    check(
        results, "UPG-01",
        upgraded["revision"] == first + 1
        and upgraded["status"] == "deployed"
        and container.get("resources", {}).get("requests", {}).get("cpu") == CHANGED_CPU
        and container["image"] == target_image
        and ready(),
        {"revision": upgraded["revision"], "status": upgraded["status"]},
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
    helm("rollback", RELEASE, str(first), "--wait", "--timeout", "480s", timeout=540)
    rolled_out()
    restored = history()[-1]
    container = app_container()
    check(
        results, "UPG-03",
        restored["revision"] == first + 2
        and restored["status"] == "deployed"
        and f"Rollback to {first}" in restored["description"]
        and container["image"] == start_image
        and container.get("resources", {}).get("requests", {}).get("cpu") == start_cpu
        and ready(),
        {"revision": restored["revision"], "status": restored["status"]},
    )  # fmt: skip
    print(
        json.dumps(
            {"suite": "Keeplane upgrade and rollback", "results": results}, indent=2
        )
    )
    return 1 if any(item["verdict"] == "fail" for item in results) else 0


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
