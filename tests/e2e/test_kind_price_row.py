"""One price list, written once, on every gateway copy in Kubernetes: PRC-01 to PRC-06.

Runs against the protected developer release that
``deploy/local/kind_protected.py`` installs on the kind cluster: two managed
gateway copies on one shared database, each with its model enroller. See
kubernetes-price-row-cases.md.

The gateway's admin limit, as shipped, refuses every price list. For the length
of this test, each copy's init step and enroller load the image's own
``admin_limit.py`` with the two price lines of ``PRICE_CLAUSE`` added to the
rule, from a ConfigMap, so the copies start from a base that lets the admin key
write one custom price list and delete it again. Keeplane itself is not changed:
its check on model calls still compares the whole gateway configuration, so
PRC-03 records what it answers while a list is stored. Everything is put back
afterwards. It refuses any Kubernetes context but kind-keeplane and never prints
a key or a token.
"""

import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_store_check as release
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.kubernetes]

REPORT = report_path("kind-price-row.json")
CASES = tuple(f"PRC-0{number}" for number in range(1, 7))
COPIES = protected.COPIES
STATEFULSET = "statefulset/" + release.RELEASE + "-gateway"
CONFIGMAP = "price-rule-test"
RULE_FILE = "/app/integrations/gateway/agentgateway/admin_limit.py"
ROWS = "/api/config/resources/modelCatalog"
# What a price list needs from the rule, and no more: one custom block, and the
# delete that goes back to no list.
PRICE_CLAUSE = """\
|| (request.method == "PUT" && request.path == "/api/config/resources/modelCatalog" &&
    json(request.body).resources.all(r,
      r.value.all(k, k == "custom") && r.value.custom.all(k, k == "providers")))
|| (request.method == "DELETE" &&
    request.path == "/api/config/resources/modelCatalog/default")"""
OVERRIDE = f"""

_SHIPPED_RULE = admin_rule


def admin_rule(values):
    return _SHIPPED_RULE(values) + "\\n" + {PRICE_CLAUSE!r}
"""
# Seconds a copy may take to load a change before the case fails.
LIMIT = 60
# The start of each report a copy's model enroller writes. The shared helper
# reads only the first three; the last is what a pass that failed logs.
ENROLLER_REPORTS = (
    "No model is enrolled",
    "Protected access is",
    "A model change is waiting",
    "Model enrolment did not complete",
)

# Run in the app container with its gateway address (the gateway Service) and
# admin key. It sends one admin write there, then reads two things from each
# copy, pausing 20 ms between rounds, until both show what is wanted:
# - /api/costs/models, the price list the copy has loaded and prices with;
# - /api/config/effective, which a copy builds from the shared store on each
#   read, so on its own it says nothing about what that copy has loaded.
# Only statuses, seconds and the price list part are printed.
WRITE_AND_WATCH = """
import json, os, pathlib, sys, threading, time, urllib.error, urllib.request
given = json.load(sys.stdin)
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()

def send(url, method='GET', body=None):
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(),
        {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read()
            return response.status, json.loads(raw) if method == 'GET' else None
    except urllib.error.HTTPError as error:
        return error.code, None
    except (OSError, ValueError):
        return None, None

def watch(url, result, began):
    wanted = given['want'] == 'present'
    result.update(loaded=None, effective=None)
    while True:
        if result['loaded'] is None:
            status, priced = send(url + '/api/costs/models')
            if status == 200:
                has = given['marker'] in json.dumps(priced)
                result.setdefault('first_answer_loaded_it', has == wanted)
                if has == wanted:
                    result['loaded'] = round(time.monotonic() - began, 3)
            elif 'first_answer_loaded_it' not in result:
                result['unanswered_reads'] = result.get('unanswered_reads', 0) + 1
        if result['effective'] is None:
            status, config = send(url + '/api/config/effective')
            if status == 200:
                found = (config.get('config') or {}).get('modelCatalog')
                if (given['marker'] in json.dumps(found)) == wanted and (
                        given['want'] != 'gone' or not found):
                    result['effective'] = round(time.monotonic() - began, 3)
                    result['reads_back_as'] = found
        done = result['loaded'] is not None and result['effective'] is not None
        if done or time.monotonic() - began > given['timeout']:
            return
        time.sleep(0.02)

began = time.monotonic()
out = {'copies': [{} for _ in given['urls']]}
out['status'] = send(os.environ['GATEWAY_URL'] + given['path'], given['method'],
    given['body'])[0]
out['write_seconds'] = round(time.monotonic() - began, 3)
threads = [threading.Thread(target=watch, args=(url, result, began))
    for url, result in zip(given['urls'], out['copies'])]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
print(json.dumps(out))
"""

# Admin writes sent to the gateway Service: each one's status.
SEND = """
import json, os, pathlib, sys, urllib.error, urllib.request
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
found = []
for method, path, body in json.load(sys.stdin):
    request = urllib.request.Request(os.environ['GATEWAY_URL'] + path,
        None if body is None else json.dumps(body).encode(),
        {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            found.append(response.status)
    except urllib.error.HTTPError as error:
        found.append(error.code)
print(json.dumps(found))
"""

# Each copy's stored rows of the price list kind, and its loaded rule.
STATE = """
import json, os, pathlib, sys, urllib.request
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
def read(url):
    request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)
found = []
for url in json.loads(sys.argv[1]):
    config = read(url + '/api/config')
    rules = (((config.get('ui') or {}).get('policies') or {}).get('authorization') or {}).get('rules')
    found.append({
        'rule': rules[0]['require'] if rules else '',
        'price_list': (read(url + '/api/config/effective').get('config') or {}).get('modelCatalog'),
        'stored_price_rows': sorted(row['id'] for row in
            read(url + '/api/config/resources')['resources'] if row['kind'] == 'modelCatalog'),
    })
print(json.dumps(found))
"""


def price_list(marker):
    """One custom block with one rate row, for a model name nothing else uses."""
    providers = (
        {"openai": {"models": {marker: {"rates": {"input": "7", "output": "11"}}}}}
        if marker
        else {}
    )
    return {
        "resources": [{"id": "default", "value": {"custom": {"providers": providers}}}]
    }


def watch(marker, want, method, body=None, timeout=LIMIT):
    """One write through the gateway Service, then each copy's own read."""
    given = {
        "urls": release.copy_urls(4000),
        "marker": marker,
        "want": want,
        "method": method,
        "path": ROWS + ("/default" if method == "DELETE" else ""),
        "body": body,
        "timeout": timeout,
    }
    # kubectl outlasts the script's own wait, so that wait is the real one.
    result = release.kubectl(
        "exec", "-i", "deploy/" + release.RELEASE + "-app", "-c", "app", "--",
        "python", "-c", WRITE_AND_WATCH, data=json.dumps(given), timeout=timeout + 60,
    )  # fmt: skip
    return json.loads(result.stdout.splitlines()[-1])


def put(marker, timeout=LIMIT):
    return watch(marker, "present", "PUT", price_list(marker), timeout)


def delete(marker):
    return watch(marker, "gone", "DELETE")


def reached_all(found):
    return found["status"] == 200 and all(
        copy["loaded"] is not None and copy["effective"] is not None
        for copy in found["copies"]
    )


def timings(found):
    """Seconds from just before the write, one entry per copy."""
    return {
        "write": found["status"],
        "write_seconds": found["write_seconds"],
        "loaded_seconds": [copy["loaded"] for copy in found["copies"]],
        "effective_config_seconds": [copy["effective"] for copy in found["copies"]],
    }


def state():
    return release.in_app(STATE, json.dumps(release.copy_urls(4000)))


def statuses(rows):
    return [status for status, _ in rows]


def enroller_report(copy):
    """This copy's latest enroller report, a failed pass's included."""
    logs = release.kubectl("logs", copy, "-c", "model-enroller").stdout
    for line in reversed(logs.splitlines()):
        for start in ENROLLER_REPORTS:
            if start in line:
                return line[line.index(start) :].strip()
    return None


def enroller_lines():
    """Each copy's latest report, waiting up to 60 s for a copy's first one."""
    deadline = time.monotonic() + 60
    found = [enroller_report(copy) for copy in COPIES]
    while None in found and time.monotonic() < deadline:
        time.sleep(2)
        found = [enroller_report(copy) for copy in COPIES]
    return found


def rolled_out():
    release.kubectl(
        "rollout", "status", STATEFULSET, "--timeout=300s", timeout=320
    )  # fmt: skip


def add_price_clause():
    """Start the copies from a base whose rule also carries PRICE_CLAUSE."""
    source = release.kubectl(
        "exec", "deploy/" + release.RELEASE + "-app", "-c", "app", "--",
        "cat", RULE_FILE,
    ).stdout  # fmt: skip
    release.kubectl(
        "apply", "-f", "-",
        data=json.dumps(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {"name": CONFIGMAP},
                "data": {"admin_limit.py": source + OVERRIDE},
            }
        ),
    )  # fmt: skip
    mount = {"name": CONFIGMAP, "mountPath": RULE_FILE, "subPath": "admin_limit.py"}
    change = {
        "volumes": [{"name": CONFIGMAP, "configMap": {"name": CONFIGMAP}}],
        "initContainers": [{"name": "prepare-model-enroller", "volumeMounts": [mount]}],
        "containers": [{"name": "model-enroller", "volumeMounts": [mount]}],
    }
    release.kubectl(
        "patch", STATEFULSET, "--type=strategic",
        "-p", json.dumps({"spec": {"template": {"spec": change}}}),
    )  # fmt: skip


def has_price_clause_volume():
    found = json.loads(release.kubectl("get", STATEFULSET, "-o", "json").stdout)
    volumes = found["spec"]["template"]["spec"].get("volumes", [])
    return any(volume["name"] == CONFIGMAP for volume in volumes)


def shipped_rule_and_no_row(marker, session, failures):
    """Put the release back: no price row, the shipped rule, calls served."""

    def attempt(step, call):
        try:
            if call() is False:
                failures.append(step)
        except Exception as error:  # noqa: BLE001 - its report could print a sign-in.
            failures.append(f"{step}: {type(error).__name__}")

    def no_row():
        if any(copy["stored_price_rows"] for copy in state()):
            return reached_all(delete(marker))

    def old_template():
        # Only when the copies really run the test's template: undo goes back
        # one revision, whatever it is.
        if has_price_clause_volume():
            release.kubectl("rollout", "undo", STATEFULSET)
        rolled_out()

    attempt("delete the price list", no_row)
    attempt("restore the gateway copies", old_template)
    attempt(
        "remove the test ConfigMap",
        lambda: release.kubectl(
            "delete", "configmap", CONFIGMAP, "--ignore-not-found"
        ) and None,
    )  # fmt: skip
    if session:
        attempt("enrol again", lambda: protected.wait_for_enrollers(1, timeout=300))
        attempt("serve again", lambda: session.served() == release.ANSWER)
    attempt(
        "the shipped rule is back",
        lambda: all(PRICE_CLAUSE not in copy["rule"] for copy in state()),
    )


def measure(session, marker, record):
    before_write = session.copies()
    empty_before = state()
    name = "other" + marker
    refused = [
        ["PUT", ROWS, {"resources": [{"id": "default", "value": {"base": {"providers": {}}}}]}],
        ["PUT", ROWS, {"resources": [{"id": "default", "value": {"custom": {"file": "/tmp/prices.json"}}}]}],
        ["PUT", ROWS, {"resources": [{"id": "default", "value": {"custom": {"providers": {}}, "base": {"providers": {}}}}]}],
        ["PUT", "/api/config/resources/traffic.route", {"resources": [{"value": {"name": name}}]}],
        ["PUT", "/api/config/resources/frontend.policy/tracing", {"value": {}}],
        ["DELETE", ROWS + "/" + name, None],
    ]  # fmt: skip
    answers = release.in_app(SEND, data=json.dumps(refused))
    after_refusals = state()
    record(
        "PRC-01",
        all(PRICE_CLAUSE in copy["rule"] for copy in empty_before)
        and statuses(before_write) == [200] * len(COPIES)
        and answers == [403] * len(refused)
        and all(not copy["stored_price_rows"] for copy in after_refusals),
        {
            "served_before": statuses(before_write),
            "refused": dict(
                zip(
                    (
                        "base block",
                        "file name",
                        "custom and base",
                        "a route row",
                        "a frontend row",
                        "delete of another id",
                    ),
                    answers,
                )
            ),
            "stored_after": [copy["stored_price_rows"] for copy in after_refusals],
            "price_list_before": [copy["price_list"] for copy in empty_before],
        },
    )

    pods = release.pods()
    written = put(marker)
    time.sleep(5)
    record(
        "PRC-02",
        reached_all(written) and len(pods) == 4 and release.pods() == pods,
        {
            **timings(written),
            "reads_back_as": [copy.get("reads_back_as") for copy in written["copies"]],
            "pods_and_restarts_unchanged": release.pods() == pods,
        },
    )

    each, public = session.copies(), session.call()
    record(
        "PRC-03",
        statuses(each) == [503] * len(COPIES) and public[0] == 503,
        {
            "each_copy": statuses(each),
            "public_address": public[0],
            "enrollers": enroller_lines(),
        },
    )

    emptied = watch(marker, "absent", "PUT", price_list(None))
    each = session.copies()
    record(
        "PRC-04",
        reached_all(emptied),
        {
            **timings(emptied),
            "reads_back_as": [copy.get("reads_back_as") for copy in emptied["copies"]],
            "stored": [copy["stored_price_rows"] for copy in state()],
            "model_calls": statuses(each),
        },
    )

    assert reached_all(put(marker)), "The list did not come back before its delete"
    pods = release.pods()
    removed = delete(marker)
    enrolled = protected.wait_for_enrollers(1, timeout=300)
    served = session.served()
    each = session.copies()
    record(
        "PRC-05",
        reached_all(removed)
        and enrolled
        and served == release.ANSWER
        and statuses(each) == [200] * len(COPIES)
        and release.pods() == pods,
        {
            **timings(removed),
            "reads_back_as": [copy.get("reads_back_as") for copy in removed["copies"]],
            "model_calls": statuses(each),
            "pods_and_restarts_unchanged": release.pods() == pods,
        },
    )

    pods = release.pods()
    stopped = COPIES[-1]
    release.kubectl("delete", "pod", stopped, "--wait=true", timeout=200)
    # Written while that copy is away or starting.
    written = put(marker, timeout=240)
    rolled_out()
    after = release.pods()
    returned = written["copies"][-1]
    # While the list is stored: recorded, not asserted.
    each, enrollers = session.copies(), enroller_lines()
    removed = delete(marker)
    enrolled = protected.wait_for_enrollers(1, timeout=300)
    served_again = session.copies()
    record(
        "PRC-06",
        reached_all(written)
        and returned.get("first_answer_loaded_it") is True
        and returned.get("unanswered_reads", 0) > 0
        and after[stopped][0] != pods[stopped][0]
        and all(after[name] == pods[name] for name in pods if name != stopped)
        and reached_all(removed)
        and enrolled
        and statuses(served_again) == [200] * len(COPIES)
        and release.pods() == after,
        {
            "restarted": stopped,
            **timings(written),
            "restarted_copy_unanswered_reads": returned.get("unanswered_reads", 0),
            "loaded_on_its_first_answer": returned.get("first_answer_loaded_it"),
            "other_pods_unchanged": all(
                after[name] == pods[name] for name in pods if name != stopped
            ),
            "model_calls_while_stored": statuses(each),
            "enrollers_while_stored": enrollers,
            "model_calls_after_delete": statuses(served_again),
            "no_further_restart": release.pods() == after,
        },
    )


def run_cases():
    context = protected.kubectl("config", "current-context").stdout.strip()
    assert context == protected.CONTEXT, "Not the kind-keeplane context"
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

    marker = "kprc-" + uuid.uuid4().hex[:8]
    with tempfile.TemporaryDirectory(prefix="keeplane-kprc-") as folder:
        session = None
        try:
            add_price_clause()
            rolled_out()
            # The model and developer come after the restart: freshly started
            # enrollers enrol a new model at once.
            session = release.Session(folder)
            assert session.served() == release.ANSWER, "No answer before the write"
            measure(session, marker, record)
        finally:
            shipped_rule_and_no_row(marker, session, failures)
            if session:
                protected.restore(
                    session.admin, session.admin_password, session.state, failures
                )
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "One price list on every gateway copy, PRC-01 to PRC-06",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}")
    return report


def test_kind_price_row():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
