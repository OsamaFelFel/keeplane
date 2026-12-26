"""The protected gateway limits what its admin key may write.

Run against the Docker preview started by ``python3 deploy/local/up.py``.
Keeplane's own model calls must work under the limit, other writes must be
refused and store nothing, the store check must agree with the gateway, and the
recovery in docs/guide/gateway-recovery.md must bring a cut-off gateway back.
See gateway-admin-limit-live-cases.md.
"""

import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

import pytest

from tests.e2e import test_model_setup_live as setup
from tests.e2e import test_preview_sign_in_live as preview
from tests.e2e import test_project_classes_live as classes
from tests.fixtures.class_runner import ClassRunner
from tests.support.client import RUNTIME, Browser
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.docker_only]

REPORT = report_path("gateway-admin-limit-live.json")
CASES = tuple(f"GAL-LIVE-0{number}" for number in range(1, 7))
MODELS = "/api/config/resources/llm.model"
CUSTOM = {"custom": {"formats": [{"type": "completions"}]}}

# Run in the app container, with its gateway address and admin key. Statuses
# only; the key and response bodies are never printed.
SEND = """
import json, os, pathlib, sys, urllib.error, urllib.request
key = pathlib.Path(os.environ['GATEWAY_ADMIN_KEY_FILE']).read_text().strip()
def send(method, path, body):
    data = None
    if isinstance(body, dict) and 'oversize' in body:
        data = json.dumps({'resources': [{'value': dict(body['value'], pad='x' * body['oversize'])}]}).encode()
    elif isinstance(body, str):
        data = body.encode()
    elif body is not None:
        data = json.dumps(body).encode()
    request = urllib.request.Request(os.environ['GATEWAY_URL'] + path, data=data, method=method,
        headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return None
print(json.dumps([send(*call) for call in json.loads(sys.argv[1])]))
"""

# What the running gateway carries, against what this install builds.
LOADED = """
import json, os
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from common.api import MODEL_GATEWAY as gateway
loaded = gateway.request('/api/config')[1]
try:
    gateway.require_admin_limit(loaded)
    exact = True
except ValueError:
    exact = False
status, rows = gateway.list_stored_rows()
print(json.dumps({'exact': exact, 'pins': sorted(loaded.get('frontendPolicies', {})),
    'stored': sorted(row['kind'] + ' ' + row['id'] for row in rows['resources'] if row.get('source') != 'file')}))
"""

# The stored row of one model, as the gateway holds it. These rows hold no key.
ROW = """
import json, os, sys
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from common.api import MODEL_GATEWAY as gateway
status, rows = gateway.list_stored_rows()
print(json.dumps(next((row['value'] for row in rows['resources']
    if row['id'] == sys.argv[1] and row.get('source') != 'file'), None)))
"""

# The app's own removal with its first commit made to fail, so it has to write
# the deleted model back through the gateway's limit.
RESTORE = """
import json, os, sys
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from unittest.mock import patch
from django.db import OperationalError, connections
from common.api import CATALOG, MODEL_GATEWAY, MODEL_GATEWAY_COPIES
from model_registry.removal import remove_model_setup
# The app's stores commit while they are first set up: do that before.
if CATALOG.get(sys.argv[1]) is None:
    raise SystemExit('no such model setup')
database = connections['default']
real_commit, commits = database.commit, []
def commit_fails_once():
    if not commits:
        commits.append('failed')
        raise OperationalError('commit failed')
    return real_commit()
with patch.object(database, 'commit', commit_fails_once):
    status, body = remove_model_setup(sys.argv[1], ('live-test', 'live-test'), CATALOG,
        MODEL_GATEWAY, os.environ.get('GATEWAY_FILE_CONFIG'),
        os.environ.get('PROVIDER_KEY_DIR', ''), MODEL_GATEWAY_COPIES)
print(json.dumps([status, body.get('error')]))
"""
PUT_BACK = [
    503,
    "Keeplane couldn't record the removal. "
    "The model is back in the gateway and nothing changed.",
]

# The store check's own judgement of each row, from the same parts as the rule.
JUDGE = """
import json, os, sys
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django; django.setup()
from common.api import MODEL_GATEWAY as gateway
print(json.dumps([not gateway.stored_row_problems({'kind': 'llm.model', 'value': value})
    for value in json.loads(sys.argv[1])]))
"""

# One statement on the gateway's database, as the recovery guide runs it.
DATABASE = """
import sqlite3, sys
with sqlite3.connect('/data/agentgateway.db', timeout=20) as db:
    db.execute(sys.argv[1], sys.argv[2:])
"""
# The gateway reads its own time stamps as RFC 3339.
NOW = "strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')"
INSERT = (
    "INSERT INTO agw_config_resources (kind, id, value_json, created_at, updated_at) "
    f"VALUES (?, ?, ?, {NOW}, {NOW})"
)
DELETE = "DELETE FROM agw_config_resources WHERE kind = ? AND id = ?"


def compose(*arguments, timeout=120):
    return classes.compose(
        "--profile", "runtime", *arguments, runtime=True, timeout=timeout
    )


def in_app(script, *arguments):
    result = compose("exec", "-T", "app", "python", "-c", script, *arguments)
    if result.returncode:
        raise RuntimeError("A probe in the app container failed")
    return json.loads(result.stdout.splitlines()[-1])


def send(*calls):
    return in_app(SEND, json.dumps(calls))


def loaded():
    return in_app(LOADED)


def store_check():
    """(exit code, what it said)."""
    result = compose("exec", "-T", "app", "python", "manage.py", "check_gateway_store")
    return result.returncode, result.stdout + result.stderr


def database(statement, *values):
    result = compose(
        "run", "--rm", "--no-deps", "-T", "--user", "65532:65532", "volume-init",
        "python", "-c", DATABASE, statement, *values,
    )
    if result.returncode:
        raise RuntimeError("The gateway's database could not be changed")


def service(command, *names):
    if compose(command, *names).returncode:
        raise RuntimeError(f"Could not {command} {', '.join(names)}")


def model_row(model_id, **changes):
    value = {"id": model_id, "name": model_id, "provider": "openAI", "params": {"model": "x"}}
    value.update(changes)
    return value


# The app's TLS port, in several ways of writing an address that names it.
TLS_PORT_ADDRESSES = (
    "https://app:3443/v1",
    "HTTPS://APP.Keeplane.:3443",
    "https://10.0.0.5:3443/v1",
    "https://167772165:3443/v1",
    "https://0x0a000005:3443/v1",
    "https://[2001:db8::1]:3443/v1",
    "https://[::ffff:10.0.0.5]:3443",
    "https://app:03443/v1",
    "https://app:%33443/v1",
    "https://app%3A3443/v1",
    "http://app:3443/v1",
)


def refused_writes(name):
    """Writes the limit must refuse: (label, method, path, body)."""
    calls = []
    for field in (
        "accessLog", "connect", "http", "metrics", "networkAuthorization",
        "networkExtAuthz", "proxyProtocol", "tcp", "tls", "tracing",
    ):
        path = "/api/config/resources/frontend.policy/" + field
        calls.append(("frontend " + field, "PUT", path, {"value": {}}))
    for field in ("apiKey", "authorization", "basicAuth", "cors", "csrf", "jwtAuth", "oidc"):
        path = "/api/config/resources/ui.policy/" + field
        calls.append(("ui " + field, "PUT", path, {"value": {}}))
        calls.append(("ui delete " + field, "DELETE", path, None))
    for kind in ("traffic.gateway", "traffic.route", "llm.policy", "llm.apiKey", "modelCatalog"):
        calls.append((kind, "PUT", "/api/config/resources/" + kind, {"resources": []}))
    calls.append(("whole file", "POST", "/api/config", {}))
    for label, value in (
        ("passthrough", model_row(name, passthrough="opaque")),
        ("transformation", model_row(name, requestTransformation={":path": '"/x"'})),
        ("loopback", model_row(name, params={"model": "x", "baseUrl": "http://127.0.0.1:15000"})),
        ("request headers", model_row(name, requestHeaders={"remove": ["x-a"]})),
        *(
            (address, model_row(name, params={"model": "x", "baseUrl": address}))
            for address in TLS_PORT_ADDRESSES
        ),
    ):
        calls.append((label, "PUT", MODELS, {"resources": [{"value": value}]}))
        calls.append((label + ", one row", "PUT", f"{MODELS}/{name}", {"value": value}))
    mixed = [{"value": model_row(name)}, {"value": model_row(name + "-b", passthrough="opaque")}]
    calls.append(("mixed list", "PUT", MODELS, {"resources": mixed}))
    calls.append(("no list", "PUT", MODELS, {}))
    calls.append(("not JSON", "PUT", MODELS, "{"))
    calls.append(("oversize", "PUT", MODELS, {"oversize": 3_000_000, "value": model_row(name)}))
    for suffix in ("..%2Ffrontend.policy%2Fconnect", "x%2F..%2F..%2Fui.policy%2Fapikey"):
        calls.append(("encoded id", "PUT", f"{MODELS}/{suffix}", {"value": model_row(name)}))
        calls.append(("encoded delete", "DELETE", f"{MODELS}/{suffix}", None))
    return calls


def judged_rows(prefix):
    """Rows the gateway and the store check must judge alike."""
    runner = classes.RUNNER_ADDRESS + "/v1"
    values = [
        {},
        {"provider": "anthropic"},
        {"provider": CUSTOM, "params": {"model": "x", "baseUrl": runner}},
        {"params": {"model": "x", "baseUrl": "https://host.example:8443/v1"}},
        {"params": {"model": "x", "baseUrl": "HTTPS://[2001:db8::1]/v1"}},
        {"auth": {"key": {"value": "synthetic-inline-value"}}},
        {"auth": {"key": {"value": {"file": "/provider-keys/key-" + "a" * 32}}}},
        {"provider": "bedrock"},
        {"name": "another"},
        {"params": {"model": "x", "hostOverride": "127.0.0.1:15000"}},
        {"params": {"model": "x", "baseUrl": "http://unlisted.example:8080/v1"}},
        {"params": {"model": "x", "baseUrl": "https://127.0.0.1:15000"}},
        {"params": {"model": "x", "baseUrl": "https://user@host.example/v1"}},
        {"auth": {}},
        {"auth": {"key": {"value": {"file": "/provider-keys/other"}}}},
        {"auth": {"key": {"value": {"file": "/provider-keys/key-" + "A" * 32}}}},
        *({"params": {"model": "x", "baseUrl": address}} for address in TLS_PORT_ADDRESSES),
    ]
    return [model_row(f"{prefix}-{number}", **changes) for number, changes in enumerate(values)]


def other_calls(admin, cloud, suffix, upstream):
    """The rest of Keeplane's model writes: statuses by step, and what was stored.

    A replaced shared key, an Anthropic model, a model on a connection and its
    replaced key, a move to developers' own keys, a connection's new address and
    a removed model that is put back. Leaves only ``cloud``.
    """
    key = (RUNTIME / "cloud-provider-key").read_text().strip()
    other, connected = "gal-anthropic-" + suffix, "gal-connected-" + suffix
    steps = {}

    def call(step, path, body, method="POST"):
        status, answer, _ = admin.fetch(path, body, method=method)
        steps[step] = status
        return answer

    call("replace_shared_key", f"/api/models/{cloud}/setup",
         {"key_choice": "shared", "replace_shared_key": key})
    call("add_anthropic", "/api/models",
         {"name": other, "source": "anthropic", "model": "fixture-coder",
          "key_choice": "shared", "shared_key": key})
    call("remove_anthropic", f"/api/models/{other}/setup", {}, "DELETE")
    own = "gal-own-" + suffix
    call("add_own_keys", "/api/models",
         {"name": own, "source": "anthropic", "model": "fixture-coder",
          "key_choice": "personal"})
    call("remove_own_keys", f"/api/models/{own}/setup", {}, "DELETE")
    connection = call("add_connection", "/api/connections",
                      {"name": "gal " + suffix, "kind": "openai",
                       "base_url": "https://cloud-provider:18443/v1", "key": key})
    path = "/api/connections/" + str(connection.get("id"))
    call("add_on_connection", "/api/models",
         {"name": connected, "model": "fixture-coder", "connection": connection.get("id")})
    call("replace_connection_key", path, {"key": key}, "PATCH")
    call("remove_on_connection", f"/api/models/{connected}/setup", {}, "DELETE")
    call("remove_connection", path, {}, "DELETE")

    moved = "gal-moved-" + suffix
    connection = call("add_keyless_connection", "/api/connections",
                      {"name": "gal moved " + suffix, "kind": "openai_compatible",
                       "base_url": classes.RUNNER_ADDRESS + "/v1"})
    path = "/api/connections/" + str(connection.get("id"))
    call("add_to_move", "/api/models",
         {"name": moved, "model": upstream, "connection": connection.get("id")})
    call("change_address", path, {"base_url": classes.RUNNER_ADDRESS}, "PATCH")
    row = in_app(ROW, moved)
    put_back = in_app(RESTORE, moved)
    stored = {
        "new_address_stored": bool(row)
        and row["params"].get("baseUrl") == classes.RUNNER_ADDRESS,
        "put_back": put_back == PUT_BACK,
        "stored_again": bool(row) and in_app(ROW, moved) == row,
    }
    call("remove_moved", f"/api/models/{moved}/setup", {}, "DELETE")
    call("remove_keyless_connection", path, {}, "DELETE")
    return steps, stored


def restore(password, models, state, failures):
    try:
        admin = Browser()
        if admin.login("first-admin", password)[0] != 200:
            raise RuntimeError("sign-in failed")
        for item in models:
            status = admin.fetch(f"/api/models/{item}/setup", {}, method="DELETE")[0]
            if status not in (200, 404):
                failures.append(f"model removal returned {status}")
        if state["developer"]:
            status = admin.fetch(f"/api/users/{state['developer']}", {}, method="DELETE")[0]
            if status != 200:
                failures.append(f"developer removal returned {status}")
        if state["mode"]:
            status = admin.fetch(
                "/api/data-classes/mode", {"enabled": True}, method="PUT"
            )[0]
            if status != 200:
                failures.append(f"turning data classes back on returned {status}")
        admin.fetch("/sign-out", method="POST")
    except Exception as error:  # noqa: BLE001 - report, never hide, an incomplete restore.
        failures.append(f"restore raised {type(error).__name__}")


def run_cases():
    suffix = uuid.uuid4().hex[:8]
    name, cloud, stray = "gal-" + suffix, "gal-cloud-" + suffix, "gal-stray-" + suffix
    upstream, stray_upstream = "gal-upstream-" + suffix, "gal-stray-up-" + suffix
    project = str(uuid.uuid4())
    password = (RUNTIME / "first-admin-password").read_text().strip()
    developer_name = "limit-live-" + suffix
    developer_password = uuid.uuid4().hex + uuid.uuid4().hex
    cases, failures = [], []
    state = {"mode": None, "developer": None}
    count = None
    admin = Browser()

    def record(identifier, passed, observed):
        cases.append(
            {"id": identifier, "verdict": "pass" if passed else "fail", "observed": observed}
        )
        print(identifier, cases[-1]["verdict"], json.dumps(observed), flush=True)

    with ClassRunner([upstream, stray_upstream], port=classes.RUNNER_PORT) as runner:
        try:
            assert admin.login("first-admin", password)[0] == 200
            state["mode"] = admin.fetch("/api/data-classes")[1]["enabled"]
            if state["mode"]:
                assert admin.fetch(
                    "/api/data-classes/mode", {"enabled": False}, method="PUT"
                )[0] == 200
            listing = admin.fetch("/api/models")[1]
            count = sum(bool(row.get("approved")) for row in listing["models"])
            if not preview.wait_for_report(preview.settled(count), timeout=setup.HOLD_TIMEOUT):
                raise RuntimeError("The model enroller did not settle before the cases")
            status, user, _ = admin.fetch(
                "/api/users",
                {"username": developer_name, "role": "developer", "password": developer_password},
                method="POST",
            )
            assert status == 201
            state["developer"] = user["id"]
            developer = Browser()
            assert developer.login(developer_name, developer_password)[0] == 200
            token = classes.bearer(developer)
            assert developer.fetch(
                "/api/runtime/projects",
                {"project_id": project, "name": "Admin limit " + suffix},
                method="POST",
                csrf=False,
                headers={"Authorization": "Bearer " + token},
            )[0] == 200

            # 01: the running gateway carries exactly this install's limit.
            running = loaded()
            check = store_check()[0]
            flagged = admin.fetch("/api/models")[1].get("admin_interface_not_limited")
            record(
                "GAL-LIVE-01",
                running["exact"]
                and running["pins"]
                == ["accessLog", "connect", "http", "networkAuthorization"]
                and check == 0
                and flagged is False,
                {**running, "store_check_exit": check, "flagged": flagged},
            )

            # 02: Keeplane's own add, set up, key and removal calls still work.
            added = admin.fetch(
                "/api/models",
                {"name": name, "source": "runner", "address": classes.RUNNER_ADDRESS,
                 "model": upstream},
                method="POST",
            )[0]
            cloud_added = admin.fetch(
                "/api/models",
                {"name": cloud, "source": "openai", "model": "fixture-coder",
                 "key_choice": "shared",
                 "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip()},
                method="POST",
            )[0]
            enrolled = preview.wait_for_report(preview.settled(count + 2), timeout=180)
            served = [preview.guarded(token, project, item)[0] for item in (name, cloud)]
            more, stored_checks = other_calls(admin, cloud, suffix, upstream)
            removed = admin.fetch(f"/api/models/{cloud}/setup", {}, method="DELETE")[0]
            kept = loaded()["stored"]
            record(
                "GAL-LIVE-02",
                (added, cloud_added, removed) == (200, 200, 200)
                and set(more.values()) <= {200, 201}
                and all(stored_checks.values())
                and bool(enrolled)
                and served == [200, 200]
                and kept == [f"llm.model {name}"],
                {"added": added, "cloud_added": cloud_added, "served": served,
                 "removed": removed, **more, **stored_checks},
            )

            # 03: other writes are refused and store nothing.
            preview.wait_for_report(preview.settled(count + 1), timeout=setup.HOLD_TIMEOUT)
            before = loaded()
            calls = refused_writes(stray)
            statuses = send(*[call[1:] for call in calls])
            after = loaded()
            accepted = {
                call[0]: status
                for call, status in zip(calls, statuses)
                if status not in (400, 403, 404, 405, 413, 422)
            }
            record(
                "GAL-LIVE-03",
                not accepted and after == before,
                {"writes": len(calls), "not_refused": accepted,
                 "statuses": sorted({str(status) for status in statuses}),
                 "unchanged": after == before},
            )

            # 04: the gateway and the store check judge each row alike.
            rows = judged_rows("gal-row-" + suffix)
            ours = in_app(JUDGE, json.dumps(rows))
            theirs = send(*[("PUT", MODELS, {"resources": [{"value": row}]}) for row in rows])
            send(*[("DELETE", f"{MODELS}/{row['id']}", None)
                   for row, status in zip(rows, theirs) if status == 200])
            differ = [
                number for number, (accepts, status) in enumerate(zip(ours, theirs))
                if accepts != (status != 403)
            ]
            record(
                "GAL-LIVE-04",
                not differ and ours.count(True) == 7,
                {"rows": len(rows), "statuses": theirs, "differ": differ},
            )

            # 05: a row written past the gateway gets no work and is found.
            row = model_row(
                stray, provider=CUSTOM, requestHeaders={"remove": ["x-a"]},
                params={"model": stray_upstream, "baseUrl": classes.RUNNER_ADDRESS + "/v1"},
            )
            database(INSERT, "llm.model", stray, json.dumps(row))
            time.sleep(5)
            answer = preview.guarded(token, project, stray)[0]
            reached = runner.snapshot().get(stray_upstream, 0)
            found, said = store_check()
            database(DELETE, "llm.model", stray)
            clean = store_check()[0]
            record(
                "GAL-LIVE-05",
                answer != 200 and reached == 0 and found != 0 and f"llm.model {stray}" in said
                and clean == 0,
                {"guarded_status": answer, "upstream_calls": reached,
                 "check_exit": found, "named": f"llm.model {stray}" in said,
                 "check_after_removal": clean},
            )

            # 06: a stored setting cuts the gateway off; the guide brings it back.
            database(INSERT, "frontend.policy", "connect", json.dumps({"mode": "tunnel"}))
            service("restart", "--no-deps", "gateway")
            time.sleep(5)
            cut_off = send(("GET", "/api/config", None))[0]
            blocked = store_check()
            service("stop", "model-enroller", "gateway")
            database(DELETE, "frontend.policy", "connect")
            service("start", "gateway")
            service("start", "model-enroller")
            back, served_again = None, None
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline and served_again != 200:
                time.sleep(2)
                served_again = preview.guarded(token, project, name)[0]
            back = store_check()[0]
            record(
                "GAL-LIVE-06",
                cut_off != 200 and blocked[0] != 0 and "cut off" in blocked[1]
                and served_again == 200 and back == 0,
                {"admin_status_while_stored": cut_off, "check_exit_then": blocked[0],
                 "served_after_recovery": served_again, "check_after": back},
            )
        finally:
            try:
                for kind, identifier in (("frontend.policy", "connect"), ("llm.model", stray)):
                    database(DELETE, kind, identifier)
                service("start", "gateway")
                service("start", "model-enroller")
            except (RuntimeError, OSError, subprocess.TimeoutExpired):
                failures.append("the gateway or the model enroller did not start again")
            restore(password, (name, cloud, "gal-moved-" + suffix), state, failures)
            if count is not None and not preview.wait_for_report(
                preview.settled(count), timeout=setup.HOLD_TIMEOUT
            ):
                failures.append("the model enroller did not settle after clean-up")
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "The limit on the protected gateway's admin interface",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}; {REPORT}")
    return report


def test_gateway_admin_limit_live():
    reason = preview.unavailable_reason()
    if reason:
        pytest.skip(reason)
    report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"


if __name__ == "__main__":
    reason = preview.unavailable_reason()
    if reason:
        print("Not run: " + reason)
        sys.exit(2)
    result = run_cases()
    sys.exit(int(bool(result["failed"]) or result["cleanup"] != "complete"))
