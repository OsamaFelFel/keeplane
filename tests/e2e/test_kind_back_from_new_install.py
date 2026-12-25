"""Going back to a release with an older gateway from an install that started on
this chart: UPG-09 (kubernetes-upgrade-cases.md).

Runs on the protected developer release as ``deploy/local/kind_protected.py``
installs it fresh with this chart. Such an install has no dump of the older
gateway's database, so the test follows the guide's steps: ``helm upgrade`` to
the released chart, the gateway copies stopped, its database emptied, the copies
started, and the models added again. It then upgrades to this chart and image
again (``KEEPLANE_UPGRADE_CHART``, default the repository's) and checks that
release. ``KEEPLANE_BACK_CHART`` is the released
chart's package and ``KEEPLANE_BACK_APP_IMAGE`` its app image by digest. The test
refuses any Kubernetes context but kind-keeplane and never prints a Secret.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.e2e import test_kind_app_link as link
from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_rollback as upgrade


def approved(admin):
    """The models the listing shows as approved."""
    status, listing, _ = admin.fetch("/api/models")
    assert status == 200, status
    return {row["id"] for row in listing["models"] if row.get("approved")}


def go_back(calls, chart, image):
    newer_chart = os.environ.get("KEEPLANE_UPGRADE_CHART", "deploy/helm/keeplane")
    newer_image = upgrade.app_container()["image"]
    supplied = json.loads(
        upgrade.helm("get", "values", upgrade.RELEASE, "--output", "json")
    )
    supplied["app"]["image"] = image
    database = upgrade.gateway_database(supplied)
    revision = upgrade.history()[-1]["revision"]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "values.json"
        path.write_text(json.dumps(supplied))
        path.chmod(0o600)
        wanted = upgrade.chart_gateway_images(chart, path, image)
        assert upgrade.running_gateway_images() != wanted, (
            "The released chart has the running gateway's image: nothing to prove"
        )
        mark = len(calls.rows)
        upgrade.helm("upgrade", upgrade.RELEASE, chart, "-f", str(path))
        copies = upgrade.empty_gateway_database(*database)
        upgrade.kubectl(
            "scale", "statefulset/" + upgrade.GATEWAY, f"--replicas={copies}"
        )
        upgrade.rolled_out()
        added = []
        protected.wait_for_gateway()
        for payload in link.model_payloads(*calls.models):
            status, _, _ = calls.admin.fetch("/api/models", payload, method="POST")
            added.append(status)
        answered = calls.settle(420)
        since_going_back = calls.since(mark)
        latest = upgrade.history()[-1]
        models = approved(calls.admin)
        back = (
            upgrade.app_container()["image"],
            upgrade.running_gateway_images(),
            upgrade.ready(),
        )
        forward_ok, forward = False, None
        if answered:
            forward_ok, forward = upgrade.upgrade_forward(
                calls, database, newer_chart, path, newer_image
            )
    passed = (
        latest["revision"] == revision + 1
        and latest["status"] == "deployed"
        and back == (image, wanted, True)
        and added == [200, 200]
        and models == set(calls.models)
        and answered
        and forward_ok
    )
    return passed, {
        "revision": latest["revision"],
        "status": latest["status"],
        "models_added_again": added,
        "calls": since_going_back,
        "forward_again": forward,
    }


def run_cases():
    context = protected.kubectl("config", "current-context").stdout.strip()
    assert context == protected.CONTEXT, "Not the kind-keeplane context"
    chart = os.environ.get("KEEPLANE_BACK_CHART")
    image = os.environ.get("KEEPLANE_BACK_APP_IMAGE")
    assert chart and image, "Set KEEPLANE_BACK_CHART and KEEPLANE_BACK_APP_IMAGE"
    results = []
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        with tempfile.TemporaryDirectory(prefix="keeplane-back-") as folder:
            calls = link.developer(folder)
            calls.thread.start()
            try:
                assert calls.settle(), "no protected call was answered before"
                upgrade.check(results, "UPG-09", *go_back(calls, chart, image))
            finally:
                calls.stop.set()
                calls.thread.join(timeout=90)
                kept = upgrade.remove_models(calls)
    assert not kept, f"model removal returned {kept}"
    suite = "Going back to an older gateway from a new install"
    print(json.dumps({"suite": suite, "results": results}, indent=2))
    return 1 if any(item["verdict"] == "fail" for item in results) else 0


if __name__ == "__main__":
    sys.exit(run_cases())


def test_kind_back_from_new_install(monkeypatch, report_file, request, capsys):
    monkeypatch.setattr("sys.argv", [__file__])
    assert run_cases() in (None, 0)
    from tests.support.cases import verify_cases

    output = capsys.readouterr()
    print(output.out, end="")
    verify_cases(__file__, output.out, globals().get("REPORT", report_file))


pytestmark = [pytest.mark.live, pytest.mark.kubernetes]
