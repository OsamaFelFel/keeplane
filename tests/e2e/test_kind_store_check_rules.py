"""The store check's network rules on kind: none is left behind.

The cases are in kubernetes-store-check-rules-cases.md. Runs on a kind cluster
that enforces NetworkPolicy, on the protected developer release, with a
developer's protected calls running. It installs the chart of
``KEEPLANE_MAIN_CHART``, a commit of main whose store check left its rules in
place, and upgrades to ``KEEPLANE_UPGRADE_CHART``.
"""

import json
import os
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from tests.e2e import test_kind_app_link as link
from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_rollback as upgrade
from tests.support.reporting import report_path

ROOT = link.ROOT
REPORT = report_path("kind-store-check-rules.json")
CASES = tuple(f"SCR-{number:02d}" for number in range(1, 6))
RULES = {"keeplane-gateway-store-check-egress", "keeplane-gateway-store-check-ingress"}
ON = {"networkPolicy": link.POLICIES}

pytestmark = [pytest.mark.live, pytest.mark.kubernetes]


def left():
    """The store check's rules that are in the namespace."""
    names = link.kubectl("get", "networkpolicies", "-o", "name").split()
    return {name.rsplit("/", 1)[-1] for name in names} & RULES


def refused_upgrade(chart, image):
    command = [upgrade.HELM, "--kubeconfig", upgrade.KUBECONFIG, "--namespace",
               upgrade.NAMESPACE, *link.helm_arguments(chart, image, None, ON),
               "--timeout", "240s"]
    return subprocess.run(command, capture_output=True, text=True, timeout=300,
                          cwd=ROOT, check=False)


def scenario(calls, chart, image, main, record):
    link.helm_upgrade(*main, extra=ON)
    record("SCR-01", left() == RULES and calls.settle(), {"left": sorted(left())})

    settled, seen = link.step(calls, lambda: link.helm_upgrade(chart, image, extra=ON))
    record("SCR-02", settled and not left(), {"left": sorted(left()), "calls": seen})

    # A check that fails: no gateway copy answers it.
    link.kubectl("scale", "statefulset/keeplane-gateway", "--replicas=0")
    link.kubectl("wait", "--for=delete", "pod/" + link.COPIES[0],
                 "pod/" + link.COPIES[1], "--timeout=240s", timeout=260)
    failed = refused_upgrade(chart, image)
    remaining = left()
    link.kubectl("scale", "statefulset/keeplane-gateway", "--replicas=2")
    link.rollouts()
    record(
        "SCR-03",
        failed.returncode != 0 and "pre-upgrade hooks failed" in failed.stderr
        and not remaining and calls.settle(),
        {"exit": failed.returncode, "left": sorted(remaining)},
    )

    # The release's rules are still in place: this upgrade turns them off, and
    # the store check has to pass under them.
    settled, seen = link.step(calls, lambda: link.helm_upgrade(chart, image))
    record("SCR-04", settled and not left(), {"left": sorted(left()), "calls": seen})

    # Rules the earlier chart left, the chart's own already turned off.
    link.helm_upgrade(*main, extra=ON)
    link.helm_upgrade(*main)
    remaining = left()
    time.sleep(10)
    mark = len(calls.rows)
    time.sleep(30)
    shut = calls.since(mark)
    settled, seen = link.step(calls, lambda: link.helm_upgrade(chart, image))
    record(
        "SCR-05",
        remaining == RULES and shut["refused"] > 0 and settled and not left(),
        {"left_by_the_earlier_chart": sorted(remaining), "before_the_upgrade": shut,
         "after_it": seen},
    )


def run_cases():
    env = os.environ
    chart, image = env["KEEPLANE_UPGRADE_CHART"], env["KEEPLANE_UPGRADE_APP_IMAGE"]
    main = env["KEEPLANE_MAIN_CHART"], env["KEEPLANE_MAIN_APP_IMAGE"]
    cases = []

    def record(identifier, passed, observed):
        cases.append({"id": identifier, "verdict": "pass" if passed else "fail",
                      "observed": observed})
        print(identifier, cases[-1]["verdict"], json.dumps(observed), flush=True)

    link.install_released(*main)
    with tempfile.TemporaryDirectory(prefix="keeplane-rules-") as folder:
        calls = link.developer(folder)
        calls.thread.start()
        try:
            assert calls.settle(), "no protected call was answered after the install"
            scenario(calls, chart, image, main, record)
        finally:
            calls.stop.set()
            calls.thread.join(timeout=90)
    report = {
        "suite": "The store check's network rules on Kubernetes",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed")
    return report


def test_kind_store_check_rules():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0
