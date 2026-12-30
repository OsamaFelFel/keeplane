"""A gateway copy that fell behind catches up, on the real chart.

Two managed copies on one shared PostgreSQL database, each with its model
enroller, in the protected release on kind. One copy falls behind, and each
case checks that it catches up with no container restarted. Cases CW-01 to CW-10 in kubernetes-copy-wake-cases.md.
The provider is the fixture; no real provider is called.
"""

import contextlib
import json
import os
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from tests.e2e import test_kind_protected as protected
from tests.e2e import test_kind_upgrade_store_check as release
from tests.support.client import RUNTIME
from tests.support.reporting import report_path

pytestmark = [pytest.mark.live, pytest.mark.kubernetes]

REPORT = report_path("kind-copy-wake.json")
CASES = ("CW-01", "CW-02", "CW-03", "CW-04", "CW-05", "CW-08", "CW-09", "CW-06", "CW-07", "CW-10")
COPIES = protected.COPIES
BEHIND = 1  # the copy that is cut off; rows are written through the other
ENROLLER_ROLES = ("keeplane_enroller", "keeplane_status_0", "keeplane_status_1")
WOKEN = "is being rewritten, unchanged"
UNREADABLE = "cannot be read through this gateway copy"
FAILED = "Model enrolment did not complete"
UNFIT = "it is not rewritten"
HBA = "/var/lib/postgresql/data/pg_hba.conf"
MARK = "# copy-wake-case"

# What one copy shows, read from the app container: the models it has loaded.
SERVED = """
import json, os, pathlib, sys, urllib.request
given = json.load(sys.stdin)
key = pathlib.Path(os.environ['GATEWAY_RUNTIME_KEY_FILE']).read_text().strip()
request = urllib.request.Request(given['url'] + '/v1/models',
    headers={'Authorization': 'Bearer ' + key})
with urllib.request.urlopen(request, timeout=10) as response:
    print(json.dumps(sorted(row['id'] for row in json.load(response)['data'])))
"""
# One call to one copy, so that the fixture provider records the key it sent.
CALL = """
import json, os, pathlib, sys, urllib.error, urllib.request
given = json.load(sys.stdin)
key = pathlib.Path(os.environ['GATEWAY_RUNTIME_KEY_FILE']).read_text().strip()
body = json.dumps({'model': given['model'], 'max_tokens': 4,
    'messages': [{'role': 'user', 'content': 'hi'}]}).encode()
request = urllib.request.Request(given['url'] + '/v1/chat/completions', body,
    {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
try:
    with urllib.request.urlopen(request, timeout=20) as response:
        print(json.dumps(response.status))
except urllib.error.HTTPError as error:
    print(json.dumps(error.code))
"""
# A stored row written through one copy's admin interface, as the app writes
# one. A shared key arrives on standard input and is saved as the app saves it.
STORE = """
import json, os, sys, urllib.request
sys.path.insert(0, '/app')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from integrations.gateway.selection import configured_gateway
given = json.load(sys.stdin)
admin = open(os.environ['GATEWAY_ADMIN_KEY_FILE']).read().strip()
url = given['url'] + '/api/config/resources/llm.model'
data = None
if given['method'] == 'PUT':
    value = {'id': given['name'], 'name': given['name'], 'provider': 'openAI',
        'params': {'model': given['upstream']}}
    if given.get('key'):
        path = configured_gateway().save_provider_key(
            os.environ['PROVIDER_KEY_DIR'], given['key'])
        value['auth'] = {'key': {'value': {'file': str(path)}}}
    data = json.dumps({'resources': [{'value': value}]}).encode()
else:
    url += '/' + given['name']
request = urllib.request.Request(url, data,
    {'Authorization': 'Bearer ' + admin, 'Content-Type': 'application/json'},
    method=given['method'])
with urllib.request.urlopen(request, timeout=20) as response:
    print(json.dumps(response.status))
"""


def kubectl(*args, **options):
    return release.kubectl(*args, **options)


def url(copy):
    return release.copy_urls(4000)[copy]


def in_app(script, **given):
    return release.in_app(script, data=json.dumps(given))


def served(copy=BEHIND):
    return set(in_app(SERVED, url=url(copy)))


def store(method, name, **more):
    status = in_app(
        STORE, url=url(1 - BEHIND), method=method, name=name,
        upstream=release.UPSTREAM, **more,
    )  # fmt: skip
    assert status == 200, f"The stored row was not written: {status}"


def gateway_database(statement):
    return kubectl(
        "exec", "-i", "deploy/postgres", "--", "psql", "-X", "-A", "-t", "-U",
        "keeplane", "-d", "keeplane", data=statement,
    ).stdout.strip()  # fmt: skip


def account_database(statement):
    return kubectl(
        "exec", "-i", "deploy/db", "-c", "postgres", "--", "psql", "-X", "-A", "-t",
        "-U", "postgres", "-d", "keeplane", data=statement,
    ).stdout.strip()  # fmt: skip


def access(allowed):
    """Whether the gateway database admits the copy that falls behind."""
    address = kubectl(
        "get", "pod", COPIES[BEHIND], "-o", "jsonpath={.status.podIP}"
    ).stdout.strip()
    if allowed:
        edit = f"sed -i '/{MARK}$/d' {HBA}"
    else:
        edit = f"sed -i '1i host keeplane keeplane {address}/32 reject {MARK}' {HBA}"
    kubectl(
        "exec", "deploy/postgres", "--", "sh", "-c", f"{edit}; chown postgres {HBA}"
    )
    gateway_database("SELECT pg_reload_conf()")
    time.sleep(0.5)
    if not allowed:
        gateway_database(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE client_addr = '{address}' AND usename = 'keeplane'"
        )


def restarts():
    """Every container's restart count in the gateway copy Pods."""
    return [
        kubectl(
            "get", "pod", copy, "-o",
            "jsonpath={.status.containerStatuses[*].restartCount}",
        ).stdout.split()
        for copy in COPIES
    ]  # fmt: skip


def log_since(copy, started):
    seconds = int(time.monotonic() - started) + 2
    return kubectl(
        "logs", COPIES[copy], "-c", "model-enroller", f"--since={seconds}s"
    ).stdout


def wait_until(check, timeout, message):
    deadline = time.monotonic() + timeout
    while True:
        try:
            if check():
                return
        except RuntimeError:
            pass  # a read that failed while something restarts
        if time.monotonic() >= deadline:
            raise AssertionError(message)
        time.sleep(1)


def cut_off_while(change, started, shows):
    """Cut the copy off, make ``change``, and give its enroller passes to see it."""
    access(False)
    change()
    wait_until(
        lambda: UNREADABLE in log_since(BEHIND, started),
        60,
        "The enroller did not report that it cannot read the store",
    )
    time.sleep(6)  # more than a pass
    return not shows()


def healed(shows, timeout=60):
    access(True)
    began = time.monotonic()
    wait_until(shows, timeout, "The copy did not catch up")
    return round(time.monotonic() - began, 1)


def missed_add(session, name):
    started = time.monotonic()
    key = (RUNTIME / "cloud-provider-key").read_text().strip()
    behind = cut_off_while(
        lambda: store("PUT", name, key=key), started, lambda: name in served()
    )
    seconds = healed(lambda: name in served())
    woken = WOKEN in log_since(BEHIND, started)
    return behind and woken, {"was_behind": behind, "seconds": seconds}


def guard_hash():
    """The content hash of the guard file of the copy that falls behind."""
    return kubectl(
        "exec", COPIES[BEHIND], "-c", "model-enroller", "--", "python", "-c",
        "import hashlib; "
        "print(hashlib.sha256(open('/installed/gateway.json','rb').read()).hexdigest())",
    ).stdout.strip()  # fmt: skip


def missed_key(session, name):
    """Only the key changes. The fixture records which key a call carried."""
    started = time.monotonic()
    key = "sk-fixture-" + uuid.uuid4().hex

    old = (RUNTIME / "cloud-provider-key").read_text().strip()

    def sends(expected):
        before = sum(protected.key_calls(protected.cloud_state()[0], expected))
        in_app(CALL, url=url(BEHIND), model=name)
        return sum(protected.key_calls(protected.cloud_state()[0], expected)) > before

    behind = cut_off_while(
        lambda: store("PUT", name, key=key), started, lambda: sends(key)
    )
    behind = behind and sends(old)
    guard = guard_hash()
    seconds = healed(lambda: sends(key))
    same = guard_hash() == guard
    return behind and same, {
        "was_behind": behind,
        "guard_unchanged": same,
        "seconds": seconds,
    }


def missed_removal(session, name):
    started = time.monotonic()
    behind = cut_off_while(
        lambda: store("DELETE", name), started, lambda: name not in served()
    )
    seconds = healed(lambda: name not in served())
    return behind, {"was_behind": behind, "seconds": seconds}


def lost_again(session, names):
    """Access is lost again while the copy is being woken."""
    first, second = names
    started = time.monotonic()
    cut_off_while(lambda: store("PUT", first), started, lambda: first in served())
    restored = time.monotonic()
    access(True)
    wait_until(lambda: WOKEN in log_since(BEHIND, restored), 60, "No wake after access")
    behind = cut_off_while(
        lambda: store("PUT", second), time.monotonic(), lambda: second in served()
    )
    seconds = healed(lambda: {first, second} <= served())
    for name in names:
        store("DELETE", name)
    wait_until(lambda: not set(names) & served(), 60, "The rows were not dropped")
    return behind, {"was_behind": behind, "seconds": seconds}


def approved_add(session, name):
    """A model added in Keeplane while one copy missed it is enrolled on both."""
    before = gateway_database("SELECT count(*) FROM agw_config_resources")
    answer = {}

    def add():
        # A write that reaches the copy which is cut off fails: try again.
        for _ in range(25):
            status = session.admin.fetch(
                "/api/models",
                {
                    "name": name,
                    "model": protected.OWN_UPSTREAM,
                    "source": "openai",
                    "key_choice": "shared",
                    "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip(),
                    "approved_classes": ["Public"],
                },
                method="POST",
            )[0]
            answer["status"] = status
            if status == 200:
                return
            time.sleep(0.2)

    access(False)
    adding = threading.Thread(target=add)
    adding.start()
    # Let back as soon as the row is stored, so that Keeplane's own read of
    # every copy succeeds.
    deadline = time.monotonic() + 60
    while adding.is_alive() and time.monotonic() < deadline:
        if gateway_database("SELECT count(*) FROM agw_config_resources") != before:
            break
        time.sleep(0.05)
    access(True)
    began = time.monotonic()
    adding.join(timeout=120)
    if answer.get("status") == 200:
        session.state["models"].append(name)
    enrolled = answer.get("status") == 200 and protected.wait_for_enrollers(2, 180)
    seconds = round(time.monotonic() - began, 1)
    return enrolled, {"add_answered": answer.get("status"), "seconds": seconds}


def refused_until_loaded(session, name):
    """Keeplane names the copy that has not loaded an added model, then confirms it."""
    payload = {
        "name": name,
        # Its own provider model: CW-05 has added OWN_UPSTREAM.
        "model": "kcw-upstream-" + name,
        "source": "openai",
        "key_choice": "shared",
        "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip(),
        "approved_classes": ["Public"],
    }

    def add():
        status, body, _ = session.admin.fetch("/api/models", payload, method="POST")
        return status, body

    def until(done, seconds):
        deadline = time.monotonic() + seconds
        while True:
            status, body = add()
            if done(status, body) or time.monotonic() >= deadline:
                return status, body
            # What an add that did not reach every copy may have left stored.
            with contextlib.suppress(Exception):
                store("DELETE", name)
            time.sleep(1)

    began = time.monotonic()
    access(False)
    # A request that reaches the cut-off copy fails earlier: try again.
    status, body = until(lambda status, body: status == 200 or "copies" in body, 30)
    if status == 200:
        session.state["models"].append(name)
        return False, {"answered_while_cut_off": status}
    named = [row.get("name") for row in body.get("copies", [])]
    refused = status == 503 and named == [COPIES[BEHIND]]
    with contextlib.suppress(Exception):
        store("DELETE", name)
    access(True)
    status, body = until(lambda status, body: status == 200, 60)
    if status == 200:
        session.state["models"].append(name)
    enrolled = status == 200 and protected.wait_for_enrollers(3, 60)
    return refused and enrolled, {
        "named_while_cut_off": named,
        "add_answered_after": status,
        "not_yet_confirmed": "unconfirmed" in body,
        "seconds": round(time.monotonic() - began, 1),
    }


def view_and_ask(session):
    """The admin's view names the cut-off copy and Ask refuses; both clear."""

    def states():
        status, body, _ = session.admin.fetch("/api/gateway-copies")
        if status != 200:
            return {}
        return {row["name"]: row["state"] for row in body.get("copies", [])}

    def ask():
        status, body, _ = session.admin.fetch(
            "/api/ask", {"model": session.model, "prompt": "Reply OK."}, method="POST"
        )
        error = body.get("error") if isinstance(body, dict) else None
        return status, str(error)

    def refused():
        status, error = ask()
        not_ready = error.startswith("This model is not ready")
        return states().get(COPIES[BEHIND]) == "behind" and status == 503 and not_ready

    def clear():
        return set(states().values()) == {"up_to_date"} and ask()[0] == 200

    # What the cases before this one changed is shown everywhere first.
    wait_until(clear, 240, "The copies were not all up to date")
    began = time.monotonic()
    access(False)
    try:
        wait_until(refused, 60, "The cut-off copy was not named or Ask not refused")
    finally:
        access(True)
    wait_until(clear, 60, "The view or Ask did not recover")
    return True, {"seconds": round(time.monotonic() - began, 1)}


def connected():
    """The enroller roles that hold a connection to Keeplane's database."""
    found = account_database(
        "SELECT DISTINCT usename FROM pg_stat_activity WHERE usename LIKE 'keeplane%'"
    ).split()
    return set(ENROLLER_ROLES) <= set(found)


def passes_succeed(seconds=12):
    started = time.monotonic()
    time.sleep(seconds)
    seconds_ago = int(time.monotonic() - started)
    return all(
        FAILED
        not in kubectl(
            "logs", copy, "-c", "model-enroller", f"--since={seconds_ago}s"
        ).stdout
        for copy in COPIES
    )


def reconnects():
    wait_until(connected, 60, "The enrollers held no connection to begin with")
    ended = account_database(
        "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename "
        "IN ('" + "', '".join(ENROLLER_ROLES) + "')"
    )
    wait_until(connected, 60, "The connections did not come back")
    return int(ended) >= 3 and passes_succeed(), {"ended": ended}


def database_restart():
    def database_restarts():
        return kubectl(
            "get", "pods", "-l", "app=db", "-o",
            "jsonpath={.items[0].status.containerStatuses[0].restartCount}",
        ).stdout  # fmt: skip

    before = database_restarts()
    # The server stops; Kubernetes starts it again on the same data.
    kubectl(
        "exec", "deploy/db", "-c", "postgres", "--", "sh", "-c", "kill -INT 1",
        check=False,
    )  # fmt: skip
    wait_until(lambda: database_restarts() != before, 120, "No database restart")
    wait_until(connected, 180, "The connections did not come back")
    return passes_succeed(), {"restarted": True}


def removed_and_added_back(session, name):
    """A model is removed and added back while a request to it is in flight.

    The other model is answered again long before the wait ends; the request and
    the model added back are refused by the guard that is still in place.
    """

    def add(upstream):
        payload = {
            "name": name,
            "model": upstream,
            "source": "openai",
            "key_choice": "shared",
            "shared_key": (RUNTIME / "cloud-provider-key").read_text().strip(),
            "approved_classes": ["Public"],
        }
        for _ in range(30):
            if session.admin.fetch("/api/models", payload, method="POST")[0] == 200:
                return
            time.sleep(1)
        raise AssertionError("The model was not added")

    def answers(model):
        return [row == release.ANSWER for row in session.copies(model=model)]

    add("kcw-before-" + name)
    session.state["models"].append(name)
    wait_until(lambda: all(answers(name)), 420, "The model was not enrolled")
    wait_until(lambda: all(answers(session.model)), 60, "The other is not answered")

    flight = {}

    def in_flight():
        body = {
            "model": name,
            "messages": [{"role": "user", "content": "keeplane-fixture-reply later 15"}],
            "max_tokens": 8,
        }
        began = time.monotonic()
        try:
            status = protected.post(
                session.token, session.project, json.dumps(body).encode()
            )[0]
        except Exception:  # noqa: BLE001 - its report would print the sign-in.
            status = None
        flight.update(status=status, seconds=round(time.monotonic() - began, 1))

    request = threading.Thread(target=in_flight)
    request.start()
    time.sleep(3)
    changed = time.monotonic()

    def since():
        return round(time.monotonic() - changed, 1)

    guard = guard_hash()
    status = session.admin.fetch(f"/api/models/{name}/setup", {}, method="DELETE")[0]
    assert status == 200, f"The model was not removed: {status}"
    add("kcw-after-" + name)
    added_back = since()
    # Both copies answer the other model again within seconds, not after the wait.
    wait_until(lambda: all(answers(session.model)), 30, "The other stayed refused")
    others = since()
    request.join(timeout=90)
    # The wait is 196 seconds from the add-back: until shortly before it ends, both
    # copies refuse the model added back and the guard file is the same.
    refused = same_guard = True
    while since() < added_back + 170:
        refused = refused and all(
            status in (403, 503) for status, _ in session.copies(model=name)
        )
        same_guard = same_guard and guard_hash() == guard
        time.sleep(5)
    # The provider held the request once, under the old setup only. A retry that
    # was let through would be held again.
    held = protected.cloud_state()[0].get("held", {})
    held = {key: count for key, count in held.items() if key.endswith(name)}
    passed = (
        flight.get("status") in (403, 503)
        and 15 <= flight["seconds"] < 30
        and held == {"kcw-before-" + name: 1}
        and refused
        and same_guard
    )
    return passed, {"in_flight": flight, "added_back_after": added_back,
                    "others_answered_after": others, "held_by_provider": held,
                    "added_back_refused": refused, "guard_unchanged": same_guard}  # fmt: skip


def run_cases():
    context = protected.kubectl("config", "current-context").stdout.strip()
    assert context == protected.CONTEXT, "Not the kind-keeplane context"
    cases, failures = [], []

    def run(identifier, case, *args):
        try:
            passed, observed = case(*args)
        except Exception as error:  # noqa: BLE001 - its frames could print a key.
            passed, observed = False, {"error": type(error).__name__}
            # These two carry this file's own words or a kubectl step's name;
            # another exception's text could hold a key.
            if isinstance(error, (AssertionError, RuntimeError)):
                observed["at"] = str(error)
        cases.append(
            {
                "id": identifier,
                "verdict": "pass" if passed else "fail",
                "observed": observed,
            }
        )
        print(identifier, cases[-1]["verdict"], json.dumps(observed), flush=True)

    suffix = uuid.uuid4().hex[:8]
    row = "kcw-row-" + suffix
    with tempfile.TemporaryDirectory(prefix="keeplane-kcw-") as folder:
        session = None
        try:
            session = release.Session(folder)
            first_restarts = restarts()
            began = time.monotonic()
            run("CW-01", missed_add, session, row)
            run("CW-02", missed_key, session, row)
            run("CW-03", missed_removal, session, row)
            run("CW-04", lost_again, session, (row + "-a", row + "-b"))
            run("CW-05", approved_add, session, "kcw-model-" + suffix)
            run("CW-08", refused_until_loaded, session, "kcw-loaded-" + suffix)
            run("CW-09", view_and_ask, session)
            run("CW-06", reconnects)
            run("CW-07", database_restart)
            run("CW-10", removed_and_added_back, session, "kcw-swap-" + suffix)
            if restarts() != first_restarts:
                failures.append("a gateway copy's container restarted")
            if any(UNFIT in log_since(copy, began) for copy in range(len(COPIES))):
                failures.append("an enroller would not rewrite its guard file")
        finally:
            access(True)
            if session:
                protected.restore(
                    session.admin, session.admin_password, session.state, failures
                )
                # A removed model is dropped from the guard after the hold.
                if not protected.wait_for_enrollers(0, 400):
                    failures.append("the enrollers did not drop the models")
    cleanup = "complete" if not failures else "; ".join(failures)
    report = {
        "suite": "A gateway copy that fell behind catches up, CW-01 to CW-10",
        "time_utc": datetime.now(timezone.utc).isoformat(),
        "cases": cases,
        "cleanup": cleanup,
        "passed": sum(case["verdict"] == "pass" for case in cases),
        "failed": sum(case["verdict"] == "fail" for case in cases),
    }
    REPORT.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{report['passed']} passed, {report['failed']} failed; cleanup {cleanup}")
    return report


def test_kind_copy_wake():
    # Every HTTPS call to the release trusts its test CA, as the CLI's do.
    with patch.dict(os.environ, {"SSL_CERT_FILE": str(protected.CA)}):
        report = run_cases()
    assert [case["id"] for case in report["cases"]] == list(CASES)
    assert report["failed"] == 0 and report["cleanup"] == "complete"
