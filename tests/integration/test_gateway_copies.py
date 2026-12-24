"""The gateway copies view, what Ask needs from every copy, and check cleanup.

Cases GC-01 to GC-20 in tests/integration/gateway-copies-cases.md. Every gateway
here is the in-memory one, over the copies of tests/unit/test_loaded_confirm.py;
the records are the app's own.
"""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.test import Client
from django.utils import timezone
from integrations.gateway.agentgateway.copies import CopyReadback
from model_registry import copy_state, key_checks, use_cases, views
from model_registry.chat import NOT_READY, ask_model
from model_registry.copy_state import ProtectedInstall, protected_install, report
from model_registry.fingerprints import fingerprint
from model_registry.models import ModelApproval

from tests.unit.test_loaded_confirm import COPY_0, COPY_1, KEY, NEW_KEY, Install

MODEL = "team-model"
UPSTREAM = "upstream-secret-marker"
ADDRESS_MARKER = "gateway-copies"


class Copies(Install):
    """Two copies whose guard carries the app's approved records."""

    def __init__(self, tmp_path, catalog):
        super().__init__(tmp_path)
        self.catalog = catalog
        for gateway in self.copies_of.values():
            gateway.runtime_health = lambda: (
                200,
                {"configReload": {"synchronized": True, "lastError": None}},
            )

    def add(self, model_id=MODEL, key_choice="none"):
        self.store.register_models(
            [
                {
                    "id": model_id,
                    "name": model_id,
                    "provider": {"custom": {"formats": [{"type": "completions"}]}},
                    "params": {"model": UPSTREAM},
                }
            ]
        )
        rows = self.store.list_model_definitions()[1]["resources"]
        self.catalog.approve(
            model_id, [], fingerprint(model_id, rows), None,
            owned_by_keeplane=True, key_choice=key_choice,
        )

    def declaration(self, name):
        if name in self.frozen_guard:
            return self.frozen_guard[name]
        gateway = self.copies_of[name]
        if not gateway.enrolled or not gateway.readable:
            return None
        loaded = gateway.read_loaded_models()
        models = {
            row["model_id"]: {
                "fingerprint": row["gateway_fingerprint"],
                "key_choice": row["key_choice"],
            }
            for row in ModelApproval.objects.values()
            if row["model_id"] in loaded.names
        }
        return {"applied_digest": loaded.digest, "models": models} if models else None

    def install(self):
        return ProtectedInstall(list(self.copies_of.items()), self.declaration)

    def view(self, later=0):
        sleeps = []
        result = report(
            self.install(),
            None,
            now=timezone.now() + timedelta(seconds=later),
            sleep=sleeps.append,
        )
        self.sleeps = sleeps
        return result

    def ask(self, model_id=MODEL):
        sent = []
        answer = {"choices": [{"message": {"content": "OK"}}]}
        self.store.call_model = lambda body, **limits: (
            sent.append(body) or (200, answer)
        )
        status, body = ask_model(
            {"model": model_id, "prompt": "Hello"},
            self.catalog,
            self.store,
            None,
            self.install(),
        )
        return status, body, len(sent)


@pytest.fixture
def copies(domain_services, tmp_path):
    return Copies(tmp_path, domain_services.catalog)


def states(result):
    return {row["name"]: row["state"] for row in result["copies"]}


BOTH_UP = {COPY_0: "up_to_date", COPY_1: "up_to_date"}


def test_gc_01_ask_is_sent_when_every_copy_shows_the_model(copies):
    copies.add()

    assert copies.ask()[0::2] == (200, 1)
    assert states(copies.view()) == BOTH_UP
    assert [row["model"] for row in copies.view()["shown"]] == [MODEL]


def _behind(copies):
    copies.behind()
    copies.add()


def _cut_off_the_store(copies):
    copies.copies_of[COPY_1].current_model_definitions = lambda: (503, {})


def _unreadable(copies):
    copies.unreadable()


def _names_only(copies):
    copies.copies_of[COPY_1].enrolled = False


def _no_guard(copies):
    copies.frozen_guard[COPY_1] = None


def _old_guard(copies):
    guard = copies.declaration(COPY_1)
    copies.frozen_guard[COPY_1] = {**guard, "applied_digest": "0" * 64}


@pytest.mark.parametrize(
    "fault",
    [_behind, _cut_off_the_store, _unreadable, _names_only, _no_guard, _old_guard],
    ids=lambda fault: fault.__name__.strip("_"),
)
def test_gc_02_ask_sends_nothing_unless_every_copy_shows_it(copies, fault):
    if fault is not _behind:
        copies.add()
    fault(copies)

    assert copies.ask() == (503, {"error": NOT_READY}, 0)


def test_gc_03_no_copy_to_read_is_never_every_copy(copies, settings):
    copies.add()
    copies.copies_of.clear()

    assert copies.ask() == (503, {"error": NOT_READY}, 0)
    assert copies.view()["copies"] == [] and copies.view()["shown"] == []
    settings.GUARD_STATUS_CHECK = True
    for listed in ((), None):
        misconfigured = SimpleNamespace(copies=[], misconfigured=listed is None)
        assert protected_install("managed", copies.store, misconfigured).targets == []


def test_gc_04_customer_run_and_check_off_are_left_alone(copies, settings):
    listed = copies.copies
    settings.GUARD_STATUS_CHECK = True
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"
    assert protected_install("existing", copies.store, listed) is None
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = ""
    assert protected_install("managed", copies.store, listed) is None


def test_gc_05_the_preview_reads_its_one_gateway(copies, settings):
    settings.GUARD_STATUS_CHECK = False
    settings.RUNTIME_GUARD_MANIFEST_FILE = "/installed/manifest.json"

    install = protected_install(
        "managed", copies.store, SimpleNamespace(copies=[], misconfigured=False)
    )

    assert [name for name, _ in install.targets] == [None]


def test_gc_06_a_change_the_guard_does_not_carry_waits_then_is_behind(copies):
    copies.add()
    copies.frozen_guard[COPY_1] = copies.declaration(COPY_1)
    copies.add("second-model")

    early = copies.view(later=10)
    late = copies.view(later=301)

    assert states(early)[COPY_1] == "not_yet_shown"
    change = early["copies"][1]["changes"][0]
    assert (change["model"], change["kind"]) == ("second-model", "added")
    assert change["since"] and 280 < change["seconds_left"] <= 290
    assert "second-model" not in [row["model"] for row in early["shown"]]
    assert states(late) == {COPY_0: "up_to_date", COPY_1: "behind"}


def test_gc_07_a_removed_model_the_guard_still_lists(copies, domain_services):
    copies.add()
    copies.add("second-model")
    copies.frozen_guard[COPY_1] = copies.declaration(COPY_1)
    domain_services.catalog.remove("second-model")
    copies.store.remove_model("second-model")

    change = copies.view()["copies"][1]["changes"][0]

    assert (change["model"], change["kind"]) == ("second-model", "removed")


def test_gc_08_a_copy_that_has_not_loaded_a_change_is_behind_at_once(copies):
    copies.add()
    copies.behind()
    copies.add("second-model")

    row = copies.view()["copies"][1]

    assert row["state"] == "behind"
    assert {"kind": "not_loaded", "model": "second-model"} in row["problems"]


def test_gc_09_three_failed_store_reads_a_second_apart(copies):
    copies.add()
    reads = []
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        reads.append(1) or (503, {"error": "private gateway text"})
    )

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("behind", [{"kind": "store"}])
    assert len(reads) == 3 and copies.sleeps == [1.0, 1.0]


def test_gc_10_a_store_read_that_recovers_is_not_behind(copies):
    copies.add()
    good = copies.copies_of[COPY_1].current_model_definitions
    answers = [(503, {}), (503, {})]
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        answers.pop() if answers else good()
    )

    assert states(copies.view()) == BOTH_UP


def test_gc_11_unreadable_and_failed_reload(copies, caplog):
    copies.add()
    copies.unreadable()
    assert states(copies.view())[COPY_1] == "unreadable"
    copies.copies_of[COPY_1].readable = True
    copies.copies_of[COPY_1].runtime_health = lambda: (
        200,
        {"configReload": {"synchronized": False, "lastError": "private-reload-text"}},
    )

    row = copies.view()["copies"][1]

    assert (row["state"], row["problems"]) == ("behind", [{"kind": "reload_failed"}])
    assert "private-reload-text" in caplog.text


def test_gc_12_file_models_and_models_never_enrolled(copies, domain_services):
    for gateway in copies.copies_of.values():
        gateway.loaded["llm"] = {"models": [{"name": "local-fixture"}]}
        gateway.holds = {
            "local-fixture": {"provider": "openAI", "params": {"model": "x"}}
        }
    copies.enrolled = False
    for gateway in copies.copies_of.values():
        gateway.enrolled = False

    fresh = copies.view()

    assert states(fresh) == BOTH_UP and fresh["never_enrolled"] == []

    for gateway in copies.copies_of.values():
        gateway.holds, gateway.enrolled = None, True
        gateway.loaded.pop("llm")
    copies.store.register_models(
        [{"id": "outside", "name": "outside", "provider": "bedrock", "params": {}}]
    )
    rows = copies.store.list_model_definitions()[1]["resources"]
    domain_services.catalog.approve(
        "outside", [], fingerprint("outside", rows), None, key_choice="none"
    )

    result = copies.view(later=1000)

    assert result["never_enrolled"] == ["outside"] and states(result) == BOTH_UP


def test_gc_13_the_api_is_for_admins_and_says_only_names(
    copies, domain_services, monkeypatch
):
    copies.add(key_choice="none")
    copies.copies_of[COPY_1].current_model_definitions = lambda: (
        503,
        {"error": "private-gateway-text"},
    )
    monkeypatch.setattr("common.api.IDENTITY", domain_services.identity)
    monkeypatch.setattr(views, "copies_install", copies.install)
    monkeypatch.setattr(copy_state, "STORE_PAUSE", 0)
    monkeypatch.setattr(copy_state, "_cache", {})
    client = Client()

    assert client.get("/api/gateway-copies").status_code == 401
    client.cookies["keeplane_session"] = domain_services.identity.login(
        "first-admin", "first-test-password-123"
    )
    response = client.get("/api/gateway-copies")

    assert response.status_code == 200 and response.json()["applies"] is True
    text = response.content.decode()
    fingerprints = list(
        ModelApproval.objects.values_list("gateway_fingerprint", flat=True)
    )
    for secret in [UPSTREAM, ADDRESS_MARKER, "private-gateway-text", *fingerprints]:
        assert secret not in text
    reads = copies.copies_of[COPY_0].loaded_reads
    client.get("/api/gateway-copies")
    assert copies.copies_of[COPY_0].loaded_reads == reads

    monkeypatch.setattr(views, "copies_install", lambda: None)
    assert client.get("/api/gateway-copies").json() == {"applies": False}


def check_row(number, key_path=None):
    name = f"keeplane-keycheck-{number:032x}"
    value = {"id": name, "name": name, "provider": "openAI", "params": {}}
    if key_path:
        value["auth"] = {"key": {"value": {"file": key_path}}}
    return name, value


def test_gc_14_only_unapproved_check_rows_and_their_keys_go(copies, domain_services):
    store = copies.store
    directory = copies.keys
    lonely = store.save_provider_key(directory, KEY)
    shared = store.save_provider_key(directory, NEW_KEY)
    _, gone_value = check_row(1, lonely)
    _, other_value = check_row(2, shared)
    kept, kept_value = check_row(3)
    near = "keeplane-keycheck-notes"
    store.register_models(
        [
            gone_value,
            other_value,
            kept_value,
            {"id": near, "name": near, "params": {}},
            {"id": "served", "name": "served", "params": {}, "auth": other_value["auth"]},
        ]
    )
    removed = []
    store.remove_provider_key = lambda _, path: removed.append(path) or True

    left = key_checks.remove_leftover_checks(
        [store], directory, lambda model_id: model_id == kept, sleep=lambda _: None
    )

    assert left == [] and set(store.records) == {kept, near, "served"}
    assert removed == [lonely]


def test_gc_15_a_row_that_cannot_be_removed_is_named(copies, caplog):
    name, value = check_row(4)
    copies.store.register_models([value])
    copies.store.withdraw_model = lambda _: (503, {})

    left = key_checks.remove_leftover_checks(
        [copies.store], copies.keys, lambda _: False, sleep=lambda _: None
    )

    assert left == [name] and name in caplog.text
    assert copies.view()["leftover_checks"] == [name]


def test_gc_16_a_lost_write_back_is_written_again(copies, monkeypatch):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    mgmt = copies.management()
    persisted = []
    assert mgmt.tried(lambda: persisted.append(1) or len(persisted) == 3)
    copies.step = False
    once = []
    assert not copies.management().tried(lambda: once.append(1))
    assert (len(persisted), len(once)) == (3, 1)


@pytest.mark.parametrize("step", [True, False], ids=["protected", "check off"])
def test_gc_17_a_replacement_survives_one_lost_write(copies, monkeypatch, step):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    copies.step = step
    body = {"name": "m", "model": "u", "source": "openai", "key_choice": "shared"}
    assert copies.management().add({**body, "shared_key": KEY})[0] == 200
    copies.copies.confirm = lambda *args: CopyReadback(2, 1)
    change, writes = copies.store.change_model, []
    copies.store.change_model = lambda model_id, value: (
        writes.append(1) or ((503, {}) if len(writes) == 2 else change(model_id, value))
    )
    withdraw, lost = copies.store.withdraw_model, []
    copies.store.withdraw_model = lambda model_id: (
        withdraw(model_id) if lost else lost.append(1) or (503, {})
    )
    before = dict(copies.store.records["m"]["value"])

    status, _ = copies.management().setup(
        "m", {"key_choice": "shared", "replace_shared_key": NEW_KEY}
    )

    assert status == 503
    restored = copies.store.records["m"]["value"] == before
    checks = [name for name in copies.store.records if key_checks.is_check_row(name)]
    # A protected install retries both writes. Elsewhere one attempt is made, as
    # before: the check model stays and the replacement stops there.
    assert (restored, checks == []) == (True, step)
    assert len(writes) == (3 if step else 0)


@pytest.mark.parametrize("step", [True, False], ids=["protected", "check off"])
def test_gc_18_a_restored_approval_then_a_lost_write_back(copies, monkeypatch, step):
    monkeypatch.setattr(key_checks, "ATTEMPT_WAITS", (0, 0, 0))
    copies.step = step
    body = {"name": "m", "model": "u", "source": "openai", "key_choice": "shared"}
    assert copies.management().add({**body, "shared_key": KEY})[0] == 200
    complete = [False]
    copies.copies.confirm = lambda *args: CopyReadback(2, 2 if complete[0] else 1)
    change, writes = copies.store.change_model, []
    # The second request's write back, the fourth write, is lost once.
    copies.store.change_model = lambda model_id, value: (
        writes.append(1) or ((503, {}) if len(writes) == 4 else change(model_id, value))
    )

    def replace():
        return copies.management().setup(
            "m", {"key_choice": "shared", "replace_shared_key": NEW_KEY}
        )

    def pinned_is_stored():
        rows = copies.store.list_model_definitions()[1]["resources"]
        approval = copies.catalog.get("m")
        return approval["gateway_fingerprint"] == fingerprint("m", rows)

    assert replace()[0] == 503 and pinned_is_stored()
    assert replace()[0] == 503
    assert pinned_is_stored() is step
    if step:
        return
    # The state without the retry, and the recovery guide's way out of it.
    assert replace()[0] == 409
    complete[0] = True
    assert copies.store.remove_model("m")[0] == 200
    assert copies.management().add({**body, "shared_key": NEW_KEY})[0] == 200
    assert pinned_is_stored()


@pytest.mark.parametrize("mode", ["existing", "managed"])
def test_gc_19_customer_run_and_check_off_routes_are_as_before(
    copies, domain_services, monkeypatch, settings, mode
):
    copies.add()
    copies.behind()
    settings.GUARD_STATUS_CHECK = mode == "existing"
    settings.RUNTIME_GUARD_MANIFEST_FILE = ""
    monkeypatch.setenv("GATEWAY_MODE", mode)
    monkeypatch.delenv("GATEWAY_FILE_CONFIG", raising=False)
    monkeypatch.setattr("common.api.IDENTITY", domain_services.identity)
    for module in (use_cases, views):
        monkeypatch.setattr(module, "MODEL_GATEWAY", copies.store)
        monkeypatch.setattr(module, "CATALOG", domain_services.catalog)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY_COPIES", copies.copies)
    monkeypatch.setattr(views, "MODEL_GATEWAY_COPIES", copies.copies, raising=False)
    answer = {"choices": [{"message": {"content": "OK"}}]}
    copies.store.call_model = lambda body, **limits: (200, answer)
    client = Client()
    client.cookies["keeplane_session"] = domain_services.identity.login(
        "first-admin", "first-test-password-123"
    )
    before = copies.reads()

    asked = client.post(
        "/api/ask",
        {"model": MODEL, "prompt": "Hello"},
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )

    assert (asked.status_code, asked.json()) == (200, {"model": MODEL, "answer": "OK"})
    assert "gateway_copies" not in client.get("/api/models").json()
    assert client.get("/api/gateway-copies").json() == {"applies": False}
    assert copies.reads() == before


def test_gc_20_a_developer_cannot_read_the_view(domain_services, monkeypatch):
    identity = domain_services.identity
    monkeypatch.setattr("common.api.IDENTITY", identity)
    admin = identity.login("first-admin", "first-test-password-123")
    identity.create_user(
        {
            "username": "dev-one",
            "password": "developer-password-123",
            "role": "developer",
        },
        identity.authenticated_user(admin).pk,
    )
    client = Client()
    client.cookies["keeplane_session"] = identity.login(
        "dev-one", "developer-password-123"
    )

    assert client.get("/api/gateway-copies").status_code == 403
