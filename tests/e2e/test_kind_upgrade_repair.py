"""An upgrade that repairs a gateway that is not answering: UPG-07.

Runs against the protected developer release that
``deploy/local/kind_protected.py`` installs on the kind cluster, in the job of
test_kind_upgrade_store_check.py, after it. It takes every gateway copy down
with a wrong database address, shows that the store check stops the upgrade
that corrects it, and then runs the commands of "A gateway that is not
answering for another reason" in docs/guide/gateway-recovery.md as written.
See kubernetes-upgrade-cases.md.

``KEEPLANE_UPGRADE_CHART`` names this release's chart (default: the
repository's). It refuses any Kubernetes context but kind-keeplane and never
prints a key or a token.
"""

import json
import os
import shlex
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_rollback as upgrade
from tests.e2e import test_kind_upgrade_store_check as store
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.kubernetes]

REPORT = report_path("kind-upgrade-repair.json")
COPIES = store.COPIES
STATEFULSET = store.RELEASE + "-gateway"
SECTION = "## A gateway that is not answering for another reason"
# A database name the cluster does not know.
MOVED = "@gateway-database-moved:"
OFF_NOTE = "The gateway store check is off"


def release_values():
    return json.loads(
        upgrade.helm("get", "values", store.RELEASE, "--output", "json")
    )


def values_file(folder, name, values):
    path = Path(folder) / name
    path.write_text(json.dumps(values))
    path.chmod(0o600)
    return str(path)


def helm_upgrade(chart, values, *extra):
    """`helm upgrade` with a values file: what it printed; raises on failure."""
    return upgrade.helm(
        "upgrade", store.RELEASE, chart, "-f", values, *extra, timeout=300
    )


def gateway_pods():
    """Each copy's pod: whether it is ready and at the latest template."""
    latest = json.loads(
        store.kubectl("get", "statefulset", STATEFULSET, "-o", "json").stdout
    )["status"].get("updateRevision")
    found = {}
    for pod in json.loads(store.kubectl("get", "pods", "-o", "json").stdout)["items"]:
        name = pod["metadata"]["name"]
        if name not in COPIES or pod["metadata"].get("deletionTimestamp"):
            continue
        statuses = pod["status"].get("containerStatuses", [])
        found[name] = {
            "ready": bool(statuses) and all(item["ready"] for item in statuses),
            "latest": pod["metadata"]["labels"]["controller-revision-hash"] == latest,
            "restarts": sum(item["restartCount"] for item in statuses),
        }
    return found


def until(condition, message, timeout=240):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, message
        time.sleep(3)


def take_down(chart, folder, good):
    """No copy answers: a wrong database address, as a chart value."""
    broken = json.loads(json.dumps(good))
    database = broken["agentgateway-standalone"]["database"]["postgres"]
    assert "@postgres:" in database["url"], "Not the fixture database's address"
    database["url"] = database["url"].replace("@postgres:", MOVED)
    # The copies still answer, so the check passes and the upgrade is made.
    helm_upgrade(chart, values_file(folder, "broken.json", broken))
    # A rolling update stops at the first copy that does not start; the other
    # keeps serving until its pod is made again, as after a node drain.
    first, last = COPIES[0], COPIES[-1]
    until(
        lambda: gateway_pods().get(last, {}).get("restarts", 0) > 0,
        "The changed copy did not fail to start",
    )
    store.kubectl("delete", "pod", first, timeout=180)

    def down():
        found = gateway_pods()
        return sorted(found) == sorted(COPIES) and all(
            pod["latest"] and not pod["ready"] and pod["restarts"] > 0
            for pod in found.values()
        )

    until(down, "Not every copy is down")


def check_job():
    result = store.kubectl(
        "get", "job", store.CHECK_JOB, "--ignore-not-found", "-o", "json"
    )
    return json.loads(result.stdout) if result.stdout.strip() else None


def repaired(session, chart, folder, record):
    """UPG-07."""
    served_first = session.served()
    good = release_values()
    corrected = values_file(folder, "corrected.json", good)
    take_down(chart, folder, good)
    broken_answer = session.call()

    # The upgrade that corrects the address, as usual: the check stops it.
    code, message, _ = store.upgrade_release(chart, good["app"]["image"])
    failed_job = check_job() or {}
    said = [
        line
        for line in store.kubectl("logs", "job/" + store.CHECK_JOB).stdout.splitlines()
        if line.strip()
    ]
    stopped = (
        code != 0
        and "pre-upgrade" in message
        and failed_job.get("status", {}).get("failed") == 1
        and len(said) == 1
        and said[0].startswith("CommandError: ")
        and all(
            phrase in said[0]
            for phrase in (
                "'A gateway that is cut off'",
                "'A gateway that is not answering for another reason'",
                "gateway.storeCheck.enabled=false",
                "docs/guide/gateway-recovery.md",
            )
        )
    )

    diagnose, repair, wait, by_hand, check_on = store.guide_commands(
        "sh", SECTION, "### Docker preview"
    )
    places = {
        "release": store.RELEASE,
        "namespace": store.NAMESPACE,
        "chart": shlex.quote(chart),
        "values-file": shlex.quote(corrected),
    }

    def run(command):
        return store.shell(store.filled(command, places))

    run(diagnose)
    began = time.monotonic()
    repair_said = run(repair)
    seconds = round(time.monotonic() - began)
    run(wait)
    # The failed Job of the stopped upgrade is still the one there: no check ran.
    job = check_job() or {}
    no_check = job.get("metadata", {}).get("uid") == failed_job.get(
        "metadata", {}
    ).get("uid")
    enrolled = protected.wait_for_enrollers(1, timeout=300)
    served = session.served()
    copies, running = session.copies(), store.loaded()
    passes = "passes the check" in run(by_hand)
    on_said = run(check_on)
    # A check that ran and passed leaves no Job behind.
    checked = check_job() is None
    served_last = session.served()
    record(
        "UPG-07",
        served_first == served == served_last == store.ANSWER
        and broken_answer != store.ANSWER
        and stopped
        and OFF_NOTE in repair_said
        and no_check
        and enrolled
        and copies == [store.ANSWER] * len(COPIES)
        and store.limited(running)
        and passes
        and OFF_NOTE not in on_said
        and checked
        and release_values()["gateway"]["storeCheck"] == {"enabled": True}
        and upgrade.history()[-1]["status"] == "deployed",
        {
            "answer_while_down": broken_answer[0],
            "upgrade_stopped_with_the_message": stopped,
            "check_off_seconds": seconds,
            "said_it_is_off": OFF_NOTE in repair_said,
            "no_check_ran": no_check,
            "copies": [status for status, _ in copies],
            "limit_on_each_copy": store.limited(running),
            "by_hand_passed": passes,
            "check_ran_when_on_again": checked,
        },
    )


def run_cases():
    context = protected.kubectl("config", "current-context").stdout.strip()
    assert context == protected.CONTEXT, "Not the kind-keeplane context"
    chart = os.environ.get("KEEPLANE_UPGRADE_CHART", "deploy/helm/keeplane")
    chart = str((store.ROOT / chart).resolve())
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
        session = store.Session(folder)
        repaired(session, chart, folder, record)
        protected.restore(
            session.admin, session.admin_password, session.state, failures
        )
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "An upgrade repairs a gateway that is not answering, UPG-07",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}")
    return report


def test_kind_upgrade_repair():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == ["UPG-07"]
    assert report["failed"] == 0 and report["cleanup"] == "complete"
